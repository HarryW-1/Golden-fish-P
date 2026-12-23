# goldenfish (GF) · Windows 与安卓辅助工具

## GF 真机采集版（独立目录）

在采集控制台选择「黑白两色」，GF 会在同一部手机上先采黑色外观，再采白色外观。其他条件保持一致。选单色或输入「白外黑内」只采一轮。有颜色条件时只读列表，同参数车源标为待核。标记为事故车的记录不参与推荐和比价，仍可查看并撤销标记。

GF 找车支持同时指定年款、上牌年份、里程和价格区间。里程可用 wkm 表示万公里，价格可用 w 表示万元。要求自动挡时，标题缺少变速箱信息的车源标为待核，不进入推荐。[回到本次更新前的 GF](https://github.com/HarryW-1/Golden-fish-P/tree/2bb692fa6cf6d9040493f5e8af562ce332b5b16e/usb)

[程序与说明](usb/GF采集说明.md) · [独立程序目录](usb/)

将仓库中的 `usb/` 整个目录取出，使用独立目录运行。从便携版复制 `runtime/`，并在该目录准备 `platform-tools/adb.exe`。使用系统 Python 3.12+ 时也可直接运行 `python -X utf8 auto_search.py`。双击 `search-usb.bat` 自动搜索或 `collect-usb.bat` 手动筛选后采集。记录保存在本地 `output/runs/`。下方旧版便携包和更新器保持独立。

**本地找车与推荐**　运行 `usb/find-usb.bat`，可直接输入“我要55的A6”，查看完整匹配、同组价差和推荐，再按预算或里程筛选。只查询已采集的本机数据库，按车况相同做乐观比较。[网页与接口说明](usb/GF找车说明.md) · [回到加接口前的采集版](https://github.com/HarryW-1/Golden-fish-P/tree/b2bdd8ca25b29f18091acf37da9fd70dd6f90e6d/usb)

**自动复核与手动找车**　运行 `usb/setup-ai.bat` 在本机配置密钥。网页默认选中 DeepSeek Flash High，必要时由 OpenAI Terra 独立复核。打开和刷新页面只查本机，主动提交自动查询时最多发出 4 次计费请求。可手动指定 DeepSeek、Terra、Luna、Sol 或选择免费的本地规则。Python 在本机筛选和排序。请勿上传密钥和本地输出。 [回到自动复核前的版本](https://github.com/HarryW-1/Golden-fish-P/tree/5e1d48efd9232d78e2c15c99f478604ac4b83acb/usb)

## Windows 便携版下载与一键更新

[下载最新版 Windows 64 位完整包](https://raw.githubusercontent.com/HarryW-1/Golden-fish-P/main/downloads/Golden-Fish-USB-Windows.zip) · [给旧版补装更新器](https://raw.githubusercontent.com/HarryW-1/Golden-fish-P/main/downloads/Golden-Fish-Updater.zip) · [历史版本](https://github.com/HarryW-1/Golden-fish-P/releases)

- **第一次使用**　解压完整包，进入 `Golden-Fish-USB`，双击 `check-usb.bat`。免安装 Python 和 Git。安卓手机用 USB 线连接电脑。首次使用可能提示下载 Google 的 Platform-Tools。
- **首次升级或从 2.1.0 及更早版本升级**　关闭检测工具。把补装包中的 `update.py` 和 `update.bat` 一起解压到原来的 `check-usb.bat` 旁边，再双击 `update.bat`。旧版更新器使用不同的文件清单，需要补装一次。
- **以后更新**　退出检测窗口，双击 `update.bat`。它从本仓库下载并校验小型更新包，不需要连接手机。若无法访问 GitHub，可继续使用当前版本。
- **恢复旧版**　旧程序会备份在 `update-backups` 的日期子目录。需要时关闭程序，将备份内的文件复制回程序目录。更新器仅替换程序文件，不改动 ADB、Python 运行环境、截图、历史记录或导出的车源。
- **检测模式**　把手机停在单车详情顶部，按回车自动读取最多 4 屏。多车列表用 L 最多读取 3 屏。1 只读取当前屏。操作说明见 [USB 检测说明](USB检测说明.txt)。

## 截图识别版（源码运行）

这部分是单独的截图识别程序，需要安装 Python 和 OCR 依赖。Windows 首次建议选 **1** 用截图核对，再选 **2** 试读安卓一屏。**3** 是可选的试验功能，需要本人在旁留意手机。普通截图和自动翻页都不依赖模拟器。

| 启动选项 | 如何使用 | 可获取的内容 |
| --- | --- | --- |
| 1 批量识别 | 把列表、详情截图放到 input 文件夹 | 配置名、标价、上牌年或完整日期、公里数、可见的颜色和地区 |
| 2 安卓只翻列表 | 手机上先选择地区、品牌等条件，停在列表顶部 | 一行或两行配置名、标价、上牌年份、里程和城市 |
| 3 安卓按关键词查看详情 | 输入如 `530Li 领先型`，先试 1 屏 | 保留列表，并尝试补全匹配车辆的上牌日期、颜色及车源编号 |

年款保留在配置名里。上牌日期只取「车辆信息」下的「上牌时间」。列表中的更新日期、详情的发布日期和强险到期日均不作为上牌日期。颜色以「车身|内饰」栏为准，不根据照片推测。只读标价，忽略底价入口和新车指导价。


先看 `examples/演示清单.html`，双击就能筛选 4 辆虚构的示例车，试试输入「丰田 苏州」或导出 CSV。无需安装软件。示例截图是 `examples/sample.png`。

适合先验证在手机上正常可见的单列车源。安卓真机可以连接电脑翻页，iPhone 可以导入普通截图。程序使用电脑本地的 RapidOCR 识别中文，不需要提供 App 密码，不把截图发给识别服务。若平台有商家导出或订阅功能，优先使用官方渠道。

## 先测试安卓能否直接读文字

单独的 Windows 便携版包含 Python 运行环境。解压后双击 `check-usb.bat`。使用代码仓库时需自备 Python 3.12 或更高版本，也可以用 `python ui_probe.py`。V2 无需 OCR。在单车详情顶部按回车会自动上滑最多 3 次，尝试合并配置、标价和下方车辆信息。在列表输入 L 最多读 3 屏。输入 1 可只读当前一屏，不滑动。设备连接和结果解读见 [USB 检测说明](USB检测说明.txt)。本工具与 `start.bat` 的 OCR 功能独立运行。

## 第一次用自己的截图

1. 解压整个文件夹。电脑先安装 [Python 3.12](https://www.python.org/downloads/)，Windows 安装时勾选 Add Python to PATH。
2. 把一两张普通截图放到 `input` 文件夹。支持 PNG、JPG、WebP。用原始竖屏截图，避免拼图和通知弹窗。列表尽量保留完整卡片。详情请从顶部截到「车辆信息」第二行，支持长详情截图的上部区域。长列表请分成普通截图，保留一张卡片重叠。
3. Windows 双击 `start.bat`。Mac 或 Linux 在项目目录打开终端运行 `sh start.sh`。首次启动会联网安装识别依赖，之后可以离线使用。
4. 选 **1**，或直接按回车。程序会读取文件夹中所有图片并打开 `output/车源.html`。下次可以把处理过的图片移出 `input`，减少等待。
5. 先和原图对照价格、年份及里程，再使用筛选。关键词之间用空格隔开，表示同时满足。浏览器允许本地文件存储时会记住筛选条件。点击「清空筛选」可重置。「导出筛选结果 CSV」可把当前结果保存到电脑，用 Excel 打开。

## 安卓手机少动手翻页

先确认平台允许辅助翻页，并用截图模式确认识别准确。只在自己信任的电脑上启用 USB 调试，这项权限允许电脑操作手机。

1. 下载 Google 官方 [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)，把解压出的 `platform-tools` 文件夹放到与 `golden_fish.py` 同一目录，或将 adb 加入 PATH。
2. 安卓手机开启开发者选项和 USB 调试。用支持传输数据的数据线连接，只接一台设备。解锁并确认这台电脑的调试授权。部分 Windows 电脑还需厂商 USB 驱动。
3. 打开车源列表，建议按最新发布排序。关闭浮窗和消息预览，保持亮屏。启动程序后选 **2**，屏数先按回车，默认只读一屏。核对终端显示的应用窗口，输入 **y** 开始。
4. 对照原屏无误后，再试 3 屏。多屏模式会向上滑动，单次最多 100 屏。前台窗口改变、识别到部分登录或验证提示、没有完整车源或整屏重复时会停止。**按 Ctrl+C 可以中止并保留已识别结果。** 运行时请留意手机，部分同窗口弹窗无法检测。
5. 用完断开手机并关闭 USB 调试。若手机禁止截图或模拟手势，改用平台允许的分享、导出功能。模拟器和 Root 都不是运行条件。

## 试验功能 3 的使用边界

仅在 GF 标准竖屏列表中使用。关闭分屏和悬浮工具。搜索词按列表**配置名**匹配，空格表示同时满足。建议只填有区分度的词，例如 `530Li 领先型`。若列表标题没有「自动挡」，给选项 3 加上这个词会导致列表无法命中。报表里的条件在读取后生效，不会限制手机操作。

程序只对确认有筛选栏、完整标题及价格的部分卡片尝试点击左侧照片。会核对当前窗口和卡片区域，再读取详情并比对配置、标价、年份和里程。匹配时发送安卓返回键。没有识别到完整详情、数据不同或返回后列表改变时会停下，可能停在详情页。请按 Ctrl+C 随时中止。若点击位置不准，请改用 1 或 2。布局变化、分辨率、加载速度和弹窗都可能造成误触或漏读。试验功能还没有在 Windows 和安卓真机上验证。

## 识别范围和数据保存

- 列表以「款」和「上牌年份 / 公里数」定位，顶部截断、无年款或无里程的条目可能跳过。遮挡和低置信度可能标成待核对，未识别价格时不参与限价筛选。OCR 可能读错数字、小数点和配置，请在 App 核实。分享文案页不用于识别，程序无需分享链接、账号、签名或密码。
- 详情优先按车源编号和价格去重。没有车源编号时按配置、年份、里程、价格和可见描述等近似去重。同批次列表和详情只在配置、上牌年、里程与报价唯一匹配且地区不冲突时尝试合并。匹配失败可能保留两行。项目不会把真实截图或清单同步到 GitHub。
- 跨批次比对 `output/seen.txt` 里的摘要。「首次」仅表示本机首次识别到这组信息。不同车可能合并，调价、更新时间或识别差异也可能让旧车再次出现。清除该文件即可重置历史。
- 每次有结果时覆盖 `output/车源.html`。如需留档请导出 CSV。若本次没有结果，旧清单保持原样。安卓即时截图只在内存中处理。请将自己的截图、清单和导出文件留在本机，避免提交到公开仓库。
- 截图测试不需要 USB 调试。若提供截图排查问题，请遮住电话、姓名、账号、通知及完整分享链接，保留车型、价格和单位。

## 命令行

在已安装依赖的 Python 3.12 环境中运行。Windows 用 `.venv\Scripts\python.exe`，Mac 和 Linux 用 `.venv/bin/python` 替换下方的 `python`。

```sh
python golden_fish.py images
python golden_fish.py android --pages 3
python golden_fish.py android --pages 1 --details "530Li 领先型"
python golden_fish.py images --input examples --output output/demo --no-open
python -m unittest -v
```

## 可复用的开源项目

- [openatx/uiautomator2](https://github.com/openatx/uiautomator2) 提供安卓控件树、元素定位和滚动，可用于需要按文字定位控件的场景。便携版目前直接使用 ADB 和安卓自带的 UI Automator。
- [openatx/adbutils](https://github.com/openatx/adbutils) 提供 Python 设备管理和 ADB 操作，适合复用连接与截图功能。
- [RapidAI/RapidOCR](https://github.com/RapidAI/RapidOCR) 提供本地文字识别，截图版已使用其 ONNX Runtime 包。

## 维护便携版

更新 `VERSION` 后执行 `python3 build_usb.py` 和 `python3 -m unittest`。打包脚本会获取并校验 Python 官方嵌入版，也可将已下载的官方压缩包路径作为第一个参数传入。发行包、补装工具、更新包及校验文件全部在 `downloads/`。便携版只打包明确列出的文件。
