# GF 本地找车

## 从一句话开始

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

口语识别用本地规则，优先支持 A6、奔驰 C 级和宝马 5 系。其他关键词按原始配置名包含匹配。多个词用空格隔开，要求同时满足。请为价格写“万”，为里程写“公里”。不确定的条件请使用更多筛选。表单与文字同时存在时取交集。不能用“不要”“或者”等复杂表述自动推断结果。

## 车源范围与推荐依据

- 只读同目录的 `output/runs/history.sqlite3`，不会操作手机、访问第三方 API 或联网取车。无数据时先运行 `search-usb.bat` 或 `collect-usb.bat`。搜“全部”只代表已采集的本地范围。历史筛选条件、采集日期和平台数据变化都会影响结果。
- 默认每种采集条件取最新一次标记为已到底的批次。可在更多筛选切换到全部历史批次。未到底的批次不参与。同指纹取最新匹配观察，列表时间或标价不同可能保留为多条，无法保证实车唯一。数量不一致或有未解析记录的批次在批次窗口提示。
- 先应用条件，然后按车系及动力标号分组，无标号时优先按车型。待复核记录显示在表中，不进推荐池。同组标价越低、里程越少、年款越新越优，权重依次为 60%、25%、15%。各项按组内百分位，平手取平均名次。跨组按相对表现选前三条。改变表格排序不会改变推荐。
- 同组可比记录至少 3 条时显示与中位价的差额，低于中位价超过 20% 时提示核实。清单标题旁的中位价包含全部匹配记录。不同配置、选装、地区和年款会带来价差。按车况相同的乐观假设比较，不推断事故、手续、实际成交价或在售状态。
- 收藏只在当前浏览器、当前端口保存记录指纹。收藏页会从历史库读取对应记录。导出 CSV 包含当前筛选的所有页，含待复核提示、原始序号和批次，可用 Excel 打开。

## 本地接口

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
.\runtime\python.exe -X utf8 -m unittest test_gf test_search test_finder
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
