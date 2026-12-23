# 轻译 SnipTrans —— 截图 OCR + 翻译工具（说明文档）

Win+Shift+S 截图后，**左键点托盘区的「译」图标**：图片里的文字被**本地 OCR** 识别并翻译成中文，以小卡片呈现。用完即走，不改变你的任何习惯。

## 一、交互流程

1. 照常按下 `Win+Shift+S` 框选截图
2. 截图完成后，**左键点托盘区的「译」图标**（右下角；也可以按 `Ctrl+Alt+T`）
3. 弹出卡片：**原文 / 译文两栏**，各自带「复制」；在原文里选中一段或一个词，绿色条给出精确翻译，「译文」对应单元同步高亮
4. 8 秒不点，按钮自动消失；`Esc` 关闭卡片

也可以不走按钮：截图后直接按全局热键 `Ctrl+Alt+T` 翻译剪贴板图片。

## 二、环境要求

- Windows 10 / 11
- Python 3.10+（安装时勾选 **Add to PATH**）

## 三、快速开始

**双击 `轻译启动器.exe`** —— 打开可视化启动器（无黑色控制台窗口，不依赖任何 Python 文件关联）：

1. 首次使用：点 **「安装依赖并启动」**，启动器自动创建虚拟环境、下载 OCR 模型（约几分钟，进度实时显示在日志区）
2. 之后每次：点 **「启动轻译」** 即可。轻译驻留在托盘区（「译」图标），启动器窗口可以关掉
3. 想退出：启动器点「停止」，或右键托盘图标 → 退出

启动器只有一枚按键：未运行时是「启动轻译」（首次使用为「安装依赖并启动」），运行中同一位置变为「停止」。运行状态每 2 秒自动感知，托盘退出后按钮自动复原；明细日志在 `logs/` 目录。

> **首次双击弹出"Windows 已保护你的电脑"？** exe 没有数字签名，SmartScreen 会拦一下：点「更多信息」→「仍要运行」。只需一次。
>
> **exe 必须留在项目目录里**（和 `sniptrans/`、`requirements.txt` 同级），它以自身位置定位项目根。

**开发者 / 备选：`launcher.pyw`**（源码入口，需系统已把 `.pyw` 关联到 pythonw；没有关联时执行 `python launcher.pyw`）。

**重新打包启动器**（改了启动器代码后）：

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --noconsole --name SnipTransLauncher --icon assets\sniptrans.ico --version-file assets\version.txt --distpath dist --workpath build --specpath build launcher.pyw
copy dist\SnipTransLauncher.exe 轻译启动器.exe
```

**命令行方式（进阶）：**

```powershell
cd OCR
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
python -m sniptrans            # 或 .venv\Scripts\pythonw.exe -m sniptrans（无窗口）
```

**自检**（验证 OCR 引擎与翻译通道是否就绪）：

```powershell
python -m sniptrans --check
```

## 四、使用方式

| 操作 | 效果 |
|---|---|
| 双击 `轻译启动器.exe` → 启动轻译 | 后台启动，托盘区出现「译」图标 |
| `Win+Shift+S` 截图 | 截图内容进入剪贴板 |
| **左键点托盘「译」图标** 或 `Ctrl+Alt+T` | 翻译剪贴板里的最新截图，右上角弹出卡片 |
| `Esc` / 卡片右上角🔴 | 关闭卡片；🟡 最小化、🟢 最大化 |
| 托盘右键 | 翻译 / 打开配置文件 / 退出 |
| 在「原文」里选中词句 | 两栏之间弹淡绿条显示**所选内容的精确翻译**；「译文」对应单元同步淡绿高亮 |
| 结果卡片「复制」 | 该单元文本进剪贴板，按钮短暂显示「已复制 ✓」 |

## 五、配置（config.json，首次运行自动生成）

| 字段 | 默认 | 说明 |
|---|---|---|
| `hotkey.enabled` | `true` | 是否启用全局热键 |
| `hotkey.translate_clipboard` | `"ctrl+alt+t"` | 翻译剪贴板图片的热键组合 |
| `ocr.min_score` | `0.5` | OCR 置信度过滤阈值 |
| `ocr.det_max_side` | `1920` | OCR 检测端缩放上限：长边超过才缩小；小截图不放大（提速关键） |
| `ocr.warmup` | `true` | 启动时后台预热 OCR（把首次十几秒的模型加载藏到托盘阶段） |
| `translate.provider` | `"auto"` | `auto`=按 `auto_chain` 自动降级；也可指定单通道 |
| `translate.auto_chain` | `["google_free","baidu","ollama"]` | 自动降级顺序 |
| `translate.target_lang` | `"zh-CN"` | 目标语言 |
| `translate.baidu.appid/secret` | `""` | 百度翻译开放平台凭据（免费申请） |
| `translate.ollama.host/model` | `http://127.0.0.1:11434` / `qwen2.5:7b` | 本地 Ollama 地址与模型 |
| `result.auto_copy_translation` | `false` | 出结果自动复制译文 |
| `log.level` | `"INFO"` | 日志级别（`logs/sniptrans.log`） |

## 六、翻译通道对比

| 通道 | 是否需要配置 | 网络 | 备注 |
|---|---|---|---|
| `google_free` | 否 | 需可达 translate.googleapis.com（大陆通常需代理） | 默认首选，零配置 |
| `baidu` | 需 appid+secret（免费额度） | 国内直连 | 注册：fanyi.baidu.com/openapi |
| `ollama` | 需本地 Ollama + 已 pull 模型 | 完全离线 | 隐私最佳；速度取决于本机 |

`provider: "auto"` 时按责任链自动降级：前一通道失败（限流、断网、未配置）自动尝试下一个，成功即用。

## 七、常见问题

- **按钮没出现？** 检查托盘是否"暂停监控"；截图后剪贴板里是否真的有图（粘到画图试试）；重启程序并看 `logs/sniptrans.log`
- **提示"OCR 引擎未安装"？** 打开启动器点「重新检测」，再点主按钮自动补装；或手动 `pip install -r requirements.txt`
- **启动器里点「启动」没反应？** 点「打开日志」看 `logs/sniptrans.log` 与 `logs/launcher.out.log`
- **第一次翻译还要等？** 启动器拉起轻译后，OCR 会在后台自动预热，正常情况下你截图点翻译时已经是热的（小截图 <0.1s、整窗 <0.6s、全屏 ~1.7s + 翻译 0.5s）。如果刚启动几秒就点，可能还会看到「正在加载 OCR 模型」提示，属一次性等待
- **装有卡巴斯基等杀毒软件？** 首次启动时它会逐个扫描 onnxruntime 的 DLL，可能拖慢十几秒（之后被缓存）；把项目目录加入杀软信任区可明显加快首次启动
- **翻译报 403/429？** Google 通道被限流/拦截，编辑 `config.json` 改用 `baidu` 或 `ollama`
- **想换热键？** 改 `hotkey.translate_clipboard`，如 `"ctrl+shift+g"`
- **杀毒软件提示？** 启动器是 PyInstaller 打包的未签名 exe，个别杀软会误报；加入信任区即可。源码全在本目录，可自行审查与重新打包

## 八、设计说明

产品定位、设计哲学与架构详见 [docs/立项说明.md](docs/立项说明.md)；历次变更见 [docs/改动记录.md](docs/改动记录.md)。

## 九、许可

MIT（OCR 模型与第三方翻译服务各受其自身条款约束）。
