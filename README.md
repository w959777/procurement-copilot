# 采购到付款工作台 · Procurement Copilot

用一套虚构制度演示企业采购从申请到付款的过程。采购员发起申请、询比价和下单，仓库按订单行收退货，财务做三单匹配、冲销和付款登记，结案时核对数量和余额。

![采购订单的实收、发票、付款和执行记录](operations-demo.png)

## 在 Windows 上运行

已安装本项目依赖的电脑可以直接在本目录运行 `python -m uvicorn app:app --host 127.0.0.1 --port 8765`。首次安装使用 Python 3.11 或以上，在 PowerShell 运行：

```powershell
cd procurement-copilot
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8765
```

打开 [申请预审](http://127.0.0.1:8765/)、[采购执行](http://127.0.0.1:8765/operations) 或 [接口文档](http://127.0.0.1:8765/docs)。申请页有三个内置样例。数据库默认为本目录下的 `reviews.sqlite3`，也可用 `PROCUREMENT_DB` 指定路径。

macOS / Linux 使用 `python3 -m venv .venv` 和 `./.venv/bin/python`，在终端运行相同的 pip 和 Uvicorn 子命令。

## 用示例库接手续做

在另一个 PowerShell 终端运行：

```powershell
.\.venv\Scripts\python.exe demo_data.py
$env:PROCUREMENT_DB = 'demo.sqlite3'
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8768
```

打开 [示例订单](http://127.0.0.1:8768/operations?review=1)。两家供应商已报价，订单已部分收货、开票和付款。查看第一张发票剩余的 ¥3,500.25，然后补收第 1、2 行各一件，开第二张发票并核对 ¥4,500.25，结清两张发票后结案。再次生成演示数据时，用 `demo_data.py --db another.sqlite3` 指定新文件。

## 三分钟演示

1. 提交「软件采购 · 缺少材料」。18,000 元、1 份报价、涉及客户数据且未完成评估。向面试官展示 P02、P03 和两条待补事项，填写审核备注并退回。
2. 提交「设备采购 · 材料齐全」。预审状态显示「待审核」，录入人工结果后才变成「已通过」。刷新后从最近申请打开它，展示审核人、理由和当时的制度版本。
3. 提交「紧急采购 · 负责人复核」。展示 P04，再在制度查询输入 `CRM`，说明自由文本检索与结构化规则的区别。

### 采购执行演示

1. 针对已审核的申请登记报价，比较总价和交期。选中报价后填写选商理由，订单各行加总须等于报价且在批准预算内。
2. 用部分收货模拟分批交付。开票时先试一个超实收数量或错单价，查看三单匹配错误，再提交正确的发票。
3. 模拟已开票的未付款品项退货。先登记引用原发票的贷项，再退货。查看净开票数量、发票余额和执行记录。
4. 按发票登记分次付款。结清已经开票的款项并核对全部实收后，可结案。剩余未交付的数量可以记录理由后做短收结案。

## 代码从哪里读

- `review.py` 中的 `Purchase` 校验输入，`assess` 计算预审状态，`search_clauses` 排序制度条款，`draft` 生成备注草稿。
- `app.py` 提供 FastAPI 接口。SQLite 存储申请、条款快照和最终决定。审核事务使用 `BEGIN IMMEDIATE` 协调并发写入。
- `operations.py` 在 SQLite 记录报价、订单和后续单据，按行计算实收、净开票和应付余额。金额以整数分存储。
- `static/workbench.js` 从表单构造 JSON，调用接口并渲染结果。
- `evaluate.py` 在固定样例上校验规则与关键词检索。 `test_workflow.py` 用临时数据库验证 API 流程。

## 运行验收

```powershell
.\.venv\Scripts\python.exe evaluate.py
.\.venv\Scripts\python.exe -m unittest -v
```

[交付与验收](交付与验收.md)包含当前结果、客户试点指标和演示范围。[学习与面试](学习与面试.md)包含源码导读、练习和自测。

## 配置模型草稿

默认使用本地模板。可在启动 Uvicorn 的进程环境中设置 `PROCUREMENT_LLM_URL`（完整的 Chat Completions 接口 URL，如 `https://api.openai.com/v1/chat/completions`）、`PROCUREMENT_LLM_MODEL` 和 `PROCUREMENT_LLM_KEY`。配置完整后，提交流程会把适用条款与结构化预审结果发给指定服务生成备注。申请标题、用途和审核人留在本地。HTTP 异常或响应异常时会回退到模板。

当前为本地单机演示。经办人由操作者录入，单据由演示者登记。实际上线涉及企业身份、附件、ERP 与银行对账；具体范围见交付与验收。模型接入通过模拟 HTTP 测试，真实供应商的草稿质量仍需另行验收。

## 客服只读查询

配置 `PROCUREMENT_SUPPORT_TOKEN` 后，受信任的客服服务可使用 Bearer 令牌请求 `GET /api/support/orders/{order_id}`。响应提供订单状态、逐行净收与净开票数量、付款汇总和台账版本。现有采购演示接口应在受控环境使用。

## 许可

[MIT](LICENSE)
