"""百度翻译开放平台通道：需 appid + secret（普通版有免费额度）。

requests 仅在 translate() 内延迟导入；模块顶部只依赖标准库。
"""
from __future__ import annotations

import hashlib
import logging
import random

from sniptrans.translate import TranslationError, chunk_text, map_units

logger = logging.getLogger("sniptrans.translate.baidu_api")

_DEFAULT_ENDPOINT = "https://fanyi.baidu.com/api/trans/vip/translate"
_DEFAULT_TIMEOUT = 10
_CHUNK_LIMIT = 1000

# 常见 error_code → 面向用户的中文说明；未收录的码原样展示服务端 error_msg
BAIDU_ERRORS: dict = {
    "52001": "服务超时",
    "52002": "翻译服务异常",
    "52003": "鉴权失败，检查 appid/secret",
    "54000": "必填参数为空",
    "54001": "签名错误，检查 appid/secret",
    "54003": "访问频率受限",
    "54004": "账户余额不足",
    "58000": "客户端 IP 非法（在百度开放平台把本机 IP 加入白名单）",
    "58002": "服务响应失败",
    "58003": "账号需实名认证",
}

# SnipTrans 内部目标语言码 → 百度 API 语言码
_BAIDU_TARGET_MAP: dict = {"zh-CN": "zh", "zh-TW": "cht", "yue": "yue"}


def map_baidu_target(target: str) -> str:
    """纯函数：zh-CN→zh，zh-TW→cht，yue→yue，其余原样返回。"""
    return _BAIDU_TARGET_MAP.get(target, target)


def parse_baidu_response(data: dict) -> list[str]:
    """纯函数：提取 trans_result 里的 dst 列表；无 trans_result 抛 TranslationError。"""
    result = data.get("trans_result") if isinstance(data, dict) else None
    if not isinstance(result, list):
        raise TranslationError("百度响应解析失败：缺少 trans_result 字段")
    return [
        item["dst"]
        for item in result
        if isinstance(item, dict) and isinstance(item.get("dst"), str)
    ]


class BaiduTranslator:
    """百度翻译通道翻译器：签名 = md5(appid+q+salt+secret) 十六进制小写。"""

    name = "baidu"
    unit_workers = 2  # 免费版 QPS 低，并发收紧

    def __init__(self, cfg: dict) -> None:
        cfg = cfg or {}
        self._appid: str = str(cfg.get("appid") or "")
        self._secret: str = str(cfg.get("secret") or "")
        self._endpoint: str = str(cfg.get("endpoint") or _DEFAULT_ENDPOINT)
        try:
            self._timeout: float = float(cfg.get("timeout") or _DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            self._timeout = float(_DEFAULT_TIMEOUT)

    def translate(self, text: str, source: str = "auto", target: str = "zh-CN") -> str:
        """逐块请求百度 API，各块 dst 以换行连接。"""
        if not self._appid or not self._secret:
            raise TranslationError(
                "百度通道未配置：请在 config.json 的 translate.baidu 填入 appid 与 secret"
                "（免费注册：https://fanyi.baidu.com/openapi）"
            )

        import requests  # 延迟导入：保证未装 requests 的环境也能导入本模块

        results: list[str] = []
        for chunk in chunk_text(text, _CHUNK_LIMIT):
            salt = str(random.randint(1_000_000_000, 9_999_999_999))  # 随机数字串
            sign = hashlib.md5(
                (self._appid + chunk + salt + self._secret).encode("utf-8")
            ).hexdigest()  # 十六进制小写
            try:
                resp = requests.get(
                    self._endpoint,
                    params={
                        "q": chunk,
                        "from": "auto" if source == "auto" else source,
                        "to": map_baidu_target(target),
                        "appid": self._appid,
                        "salt": salt,
                        "sign": sign,
                    },
                    timeout=self._timeout,
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:  # noqa: BLE001 —— 网络/HTTP/JSON 异常统一包装
                # 只记异常类型：requests 的异常消息含完整 URL，URL 的 q= 参数就是截图原文
                logger.warning("百度通道请求失败（%s）", type(exc).__name__)
                raise TranslationError(
                    f"百度通道请求失败（{type(exc).__name__}）。请检查网络后重试，"
                    "或在 config.json 将 translate.provider 改为 \"google_free\" 或 \"ollama\""
                ) from exc
            error_code = data.get("error_code") if isinstance(data, dict) else None
            if error_code:  # 百度业务错误：翻译为可读说明
                error_msg = str(data.get("error_msg") or "") if isinstance(data, dict) else ""
                detail = BAIDU_ERRORS.get(str(error_code), error_msg or "未知错误")
                logger.warning("百度翻译错误 %s: %s", error_code, detail)
                raise TranslationError(f"百度翻译错误 {error_code}: {detail}")
            dsts = parse_baidu_response(data)
            if dsts:
                results.append("\n".join(dsts))
        return "\n".join(results)

    def translate_units(self, units: list[str], source: str = "auto", target: str = "zh-CN") -> list[str]:
        """逐单元并发翻译（用于原文↔译文精确对齐），顺序与 units 一致。"""
        return map_units(self.translate, units, self.unit_workers)
