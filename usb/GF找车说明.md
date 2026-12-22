# GF 本地找车

## 选择本地或 AI

默认本地模式免费离线。双击 `setup-ai.bat`，在本机窗口对应的密码框粘贴 [OpenAI API 密钥](https://platform.openai.com/api-keys) 或 [DeepSeek API 密钥](https://platform.deepseek.com/api_keys)。确认字符数后点“保存”。Luna、Terra 和 Sol 共用 OpenAI 这一栏。留空保留原配置，输入 REMOVE 并保存会清除该服务由本工具保存的凭据。请勿把密钥放进项目、网页搜索框或聊天。

输入框接受完整密钥，也能去掉外层引号、Bearer 前缀和对应的环境变量赋值。若提示截断或打码，请使用创建时保存的完整值。出错后可以直接修改重试。图形窗口不可用时会退回控制台，输入不回显，可用鼠标右键粘贴并按回车。保存只检查本地格式和加密回读，不验证账户权限。

工具使用 Windows 当前用户的 DPAPI 加密，保存于 `%LOCALAPPDATA%\GoldenFish`。同一 Windows 账户进程可解密。进程或用户环境变量 `OPENAI_API_KEY` 和 `DEEPSEEK_API_KEY` 优先于工具保存的密钥。如果提示环境变量优先，请检查对应环境变量并重启找车服务。

在找车模式中切换本地、[GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)、[GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)、[GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)、[DeepSeek V4.1 Flash](https://api-docs.deepseek.com/quick_start/pricing/)。前三款在线模型使用 OpenAI Responses，最后一款使用 DeepSeek Chat Completions 的 `deepseek-flash` 别名。服务商可能更新别名对应的版本。“密钥已配置”仅表示本机有值，权限、余额和额度以实际请求为准。

1. 选择模型后输入需求，例如“我要55的A6，预算三十万以内，最多跑三万公里，想先看里程少的”。点击“AI 找车”、在搜索框回车或提交“应用并 AI 找车”才会调用模型。切换模型后须重新提交。快捷示例、刷新、查看全部、收藏只查本机。排序、翻页和导出不额外调用 AI。
2. 一次 AI 搜索先发送客户需求，模型返回筛选条件。Python 校验字段、应用表单限制、去重并排序。明确要求低价、低里程、新年款时优先按对应数值排序，同值沿用综合排名。未指定偏好则用原有综合推荐。检查网页上的解析标签，模型可能误解口语需求。
3. 有候选才进行第二次请求，只发送排序偏好、最多三条候选的序号、低价提示标记和 Python 算好的比较结论。例如“里程居中”“标价低于同组中位价”。此步不发送原始标题、金额、城市、里程或客户原话。首次解析会发送原话，请勿填写联系信息。模型仅解释 Python 选出的候选，不能操作手机。理由生成失败时仍保留清单并显示原因。判断车况或在售状态需另行核实。
4. 每次最多两次计费调用，无自动重试或跨服务商切换。用量按成功读取的服务商响应统计。双击 `check-ai.bat` 并按 Y 可用已配置模型做同题实测，对比本机基准车源、里程优先顺序和理由完整性。报告保存在 `output/ai-check/`，未配置的模型跳过。结论只针对该题，不能代替其他需求的人工复核。

## 从一句话开始

Sol 使用 `gpt-6.2-sol`，需求解析和推荐解释均使用 low 思考，每步最多输出 4096 tokens，超时 90 秒。它与其他模型一样只在主动选择并提交时调用。命令行可用 `python -X utf8 finder.py --query "我要55的A6" --model sol` 单独调用。

AI 提示词在 `gf_cloud.py` 的 `INTENT` 和 `EXPLAIN` 中。前者用示例区分配置全称、系列排除词、动力标号、预算和两种年份。后者限定比较范围，禁止凭里程推断车况。若返回的理由包含车况或成色判断，程序保留 Python 筛选结果、隐藏该组 AI 理由并提示复核。

DeepSeek 的需求解析和推荐理由均已开启 [思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)，使用 high 强度。每步输出上限为 8192 tokens，请求超时为 90 秒。网页显示的是服务商返回的用量。思考 tokens 已计入输出，不再另外相加，部分请求可能返回零思考用量。程序不展示或保存思考过程。Luna 和 Terra 仍关闭思考。

双击 `find-usb.bat` 启动 Python 本机服务，网页会在浏览器打开。也可进入程序目录运行 `python -X utf8 finder.py`。只需要随包的 Python 或系统 Python 3.12+。保持命令行窗口开启，退出时按 Ctrl+C。仅双击 HTML 文件无法读取本地数据库。

在输入框写需求，按回车。先看下方的条件标签，再看优先推荐和完整清单。点击卡片或清单行可查完整配置、采集条件、批次目录和原始 CSV 序号。点击“查看全部”可移除版本、价格、城市等限制并保留车系和批次范围。点击右上方本地车源库可查看采集批次。刷新按钮重新读取数据库。

| 输入示例 | 筛选含义 |
| --- | --- |
| 我要55的A6 | 仅匹配奥迪 A6 系列标题里明确标有 55 TFSI 的车，不拿排量推断标号 |
| 全部 A6L | 所有匹配 A6、A6L 的本地记录，包括 A6L e-tron |
| 55万以内的A6 | 预算上限 55 万元，不指定版本 |
| 30万内的45四驱A6 | 45 TFSI、四驱、标价不超过 30 万元 |
| A6 55 25-30万 3万公里以内 | 标价和公里数同时满足，包含上下限 |
| 2025款 55的A6 | 标题年款为 2025 |
| 2025年 A6 | 列表里程旁的年份为 2025 |
| 两年内的A6 | 只使用采集时带有 0–2 年或更窄上限标签的批次，不能按年款推算 |
| 常州 55的A6 | 匹配列表城市，不使用首页定位城市 |
| 奔驰 C260L、宝马 5系 | 两个独立搜索示例，一次输入一个 |

本地规则优先支持 A6、奔驰 C 级和宝马 5 系。其他关键词按原始配置名包含匹配。多个词用空格隔开，要求同时满足。请为价格写“万”，为里程写“公里”。不确定的条件请使用更多筛选。表单与文字同时存在时取交集。本地规则不支持排除和多选。AI 可解析额外标题关键词、排除词及排序偏好，多车型或复杂车况要求请拆开查询。

## 车源范围与推荐依据

- 只读同目录的 `output/runs/history.sqlite3`，不会操作手机或联网取车。本地模式不调用模型。无数据时先运行 `search-usb.bat` 或 `collect-usb.bat`。搜“全部”只代表已采集的本地范围。历史筛选条件、采集日期和平台数据变化都会影响结果。
- 默认每种采集条件取最新一次标记为已到底的批次。可在更多筛选切换到全部历史批次。未到底的批次不参与。同指纹取最新匹配观察，列表时间或标价不同可能保留为多条，无法保证实车唯一。数量不一致或有未解析记录的批次在批次窗口提示。
- 先应用条件，然后按车系及动力标号分组，无标号时优先按车型。待复核记录显示在表中，不进推荐池。同组标价越低、里程越少、年款越新越优，权重依次为 60%、25%、15%。各项按组内百分位，平手取平均名次。跨组按相对表现选前三条。改变表格排序不会改变推荐。
- 同组可比记录至少 3 条时显示与中位价的差额，低于中位价超过 20% 时提示核实。清单标题旁的中位价包含全部匹配记录。不同配置、选装、地区和年款会带来价差。按车况相同的乐观假设比较，不推断事故、手续、实际成交价或在售状态。
- 收藏只在当前浏览器、当前端口保存记录指纹。收藏页会从历史库读取对应记录。导出 CSV 包含当前筛选的所有页，含待复核提示、原始序号和批次，可用 Excel 打开。

## 本地接口

本地查询使用 `GET /api/search`。密钥状态由 `GET /api/models` 返回，不包含密钥。真实模型查询使用 `POST /api/ai-search`，需要 `Content-Type: application/json` 和 `X-GF-Action: search`。同机程序可以主动使用此接口，需注意本机账户访问权限。

请求样例为 `{"model":"luna","q":"我要55的A6","max_price":30}`，model 支持 luna、terra、sol、deepseek。其余参数与下表一致。返回增加 `ai` 用量、耗时、警告，推荐记录增加 `ai_reason`。也可以运行 `python -X utf8 finder.py --query "我要55的A6" --model terra`。模型调用按账户实际用量计费。

默认地址为 `http://127.0.0.1:8765/`。服务只监听本机回环地址。使用 `--port 8766` 更换端口，使用 `--no-open` 禁止自动打开浏览器。接口用 GET 请求，中文参数按 UTF-8 编码。同机程序可调用，不对其他网站开放跨域读取。

```python
from gf_finder import search

result = search("我要55的A6", max_price=30, max_km=30000)
print(result["filters"], result["total"])
by_id = {r["id"]: r for r in result["rows"]}
for key in result["recommendations"]:
    row = by_id[key]
    print(row["title"], row["city"], row["price"], row["km"], row["caution"])
```

```powershell
.\runtime\python.exe -X utf8 finder.py --query "我要55的A6"
Invoke-RestMethod 'http://127.0.0.1:8765/api/search?series=a6&badge=55&max_price=30&max_km=30000'
.\runtime\python.exe -X utf8 -m unittest test_gf test_search test_finder test_cloud
```

| GET /api/search 参数 | 单位或取值 |
| --- | --- |
| q | 中文需求，最多 120 字。留空匹配所有记录 |
| series / badge | a6、c、5 分别表示 A6、C 级、5 系。badge 取 40、45、50 或 55，指定后限定 A6 |
| min_price / max_price | 万元，含边界 |
| max_km | 公里，整数 |
| min_year / max_year | 列表年份，四位数 |
| city | 精确城市名 |
| sort | rank、price、km、year、time，依次为推荐、价格升序、公里数升序、年份降序、列表时间降序 |
| scope | latest 或 history |

返回 JSON 中的 `filters` 是实际解析条件，`series_counts` 是放宽到车系后的数量，`rows` 包含全部匹配，`recommendations` 是有序的推荐记录 ID。每条记录含 `run` 与 `row`、同组样本数 `peers`、同组中位价 `median`、中位价减标价 `saving`（万元）、复核提示 `review` 和低价提醒 `caution`。参数错误返回 400，零结果返回 200 和空列表。

## 回滚与数据保留

[仅采集版固定提交 b2bdd8c](https://github.com/HarryW-1/Golden-fish-P/tree/b2bdd8ca25b29f18091acf37da9fd70dd6f90e6d/usb) 也保存在 [rollback/usb-collector-before-finder](https://github.com/HarryW-1/Golden-fish-P/tree/rollback/usb-collector-before-finder/usb)。第二版只新增找车模块和说明，不改变采集的入口、数据库格式和历史记录。直接运行旧的采集脚本仍可工作。

需要完整恢复时，关闭服务，在新目录取出固定提交的 `usb/` 文件，复制原有 `runtime/`、`platform-tools/` 和需要保留的 `output/`。不要删除原目录。在已有 Git 克隆中也可以用下列命令另建工作目录，保留当前工作区。

```powershell
git fetch origin
git worktree add --detach ../GF-collector b2bdd8ca25b29f18091acf37da9fd70dd6f90e6d
```
