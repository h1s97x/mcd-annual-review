# 麦当劳 MCP 接入说明（MCP_INTEGRATION）

本文件记录本 Skill 与「麦当劳 MCP（`https://mcp.mcd.cn`）」的接入方式，以及**真实联调中观察到的行为**（非文档推测，均来自 2026-10-10 真实 Token 实测）。

## 1. 申请与接入

1. 打开 https://open.mcd.cn/mcp
2. 登录（手机号验证）→ 控制台 → 激活 → 申请 MCP Token → 复制。
3. Token 形如一串字母数字，请求时在 Header 携带 `Authorization: Bearer <Token>`。

WorkBuddy 配置（`~/.workbuddy/mcp.json`）：

```json
{
  "mcpServers": {
    "mcd-mcp": {
      "type": "streamablehttp",
      "url": "https://mcp.mcd.cn",
      "headers": { "Authorization": "Bearer 你的Token" }
    }
  }
}
```

- 协议：**Streamable HTTP**；客户端需支持该传输（WorkBuddy / Cherry Studio / Cursor / TRAE / VSCode 等）。
- 限速：每 Token 每分钟最多 600 次；超限返回 `429`，请降低频率。
- `401`：Token 无效/过期/未提供，检查 Authorization 头。

## 2. 实测发现（2026-10-10 真实 Token 联调）

> 以下为真实返回的观察，文档未明示，写在这里防止后人踩坑。

**① `initialize` 返回正常** —— `serverInfo: { name: "mcd-mcp", version: "1.0.0" }`，鉴权 200，服务端可用。

**② 返回体是「说明文字 + 内嵌 JSON/文本表」，不是纯 JSON。**
多数工具的 `result.content[].text` 是一段「给 LLM 的字段说明 + 一段内嵌 JSON/文本表 + 尾部提醒」。直接 `json.loads` 整段会失败。正确做法：找**信封**——第一个含 `success` / `code` 的对象。本项目 `scripts/fetch_orders.py` 已按此解析。

**③ `order-list` 在无历史订单用户下返回 `data:{}`。**
真实账号若从未下单，`data.list` 不存在。本项目对空订单做空态保护（`render(None, ...)` 显示优雅空态而非 0 报表），并默认用 `make_sample.py` 造演示数据供预览。

**④ `list-nutrition-foods` 返回约 160 条真实餐品营养表**，格式为文本表：
```
[160]{productName,nutritionDescription,energyKj,energyKcal,protein,fat,carbohydrate,sodium,calcium}:
  猪柳麦满分,null,1288,308,16,16,24,781,213
  巨无霸,null,2146,513,27,26,42,961,171
  ...
```
热量以 `energyKcal` 为准；订单单品按 `productName` 精确匹配累加。套餐名不在营养表内时仅统计可匹配单品（设计取舍：宁可少算，不瞎编）。

**⑤ `campaign-calendar` 返回 markdown 活动列表**（约 30 条），形如：
```
#### 2026年10月10日 今日
- **活动标题**：韩式风味蘸酱上新❤️就「酱」心有所「薯」
  **活动内容介绍**：🆕韩式辣椒黄油风味酱……
```
本项目解析 `#### 日期`、`**活动标题**`、`**活动内容介绍**`。

**⑥ `query-my-coupons` 在实测账号下返回「暂无可用优惠券」**，记为空（没有券名）。

**⑦ 金额单位不统一，务必显式转换。**
`order-list` 的 `realTotalAmount` 是字符串元（如 `"24.00"`），`calculate-price` 类的实付价以「分」为单位。本项目统一 `float(x or 0)` 转元后再参与计算。

**⑧ `order-list` 没有任何入参。**（2026-10-11 实测）
`inputSchema` 为 `{properties:{}}`，不接受 `page`/`pageSize`/日期范围。只能全量拉取后自行裁剪时间窗，
无法按年分页。传参也不会报错，但会被忽略。

**⑨ 套餐要读 `comboItemList`。**
`orderProductList[]` 里的套餐是一条（如「巨无霸套餐」），真正的薯条/可乐在
`orderProductList[].comboItemList[]` 里。只统计顶层会让「套餐里的薯条凭空消失」——
热量记为 0、品类也归错。本项目在 `metrics._resolve_item` 里做兜底：
套餐名匹配不到营养表时，用子项累加。

**⑩ 服务端工具比 GitHub README 新。**（2026-10-11 `tools/list` 实测：35 个）
多出 `query-promotions`（团餐满减）、`query-survey-coupon` 两个文档里没有的工具；
另外 `my-coupons`（带 `page`/`pageSize`）与 README 里的 `query-my-coupons` 指向同一能力。

**⑪ 全新账号全线为空，且 `order-list` 返回 `data:{}` 而不是 `data:{list:[]}`。**
实测一个从未下单的账号：`order-list` → `data:{}`、积分全 0、`query-my-prizes` → `prizes:[]`、
`mall-order-list` → `list:[]`、`delivery-query-addresses` → `addresses:[]`、
`query-my-coupons` → 「暂无可用优惠券」。**只有 `available-coupons`、`campaign-calendar`、
`list-nutrition-foods` 有数据**。取列表前一律 `((obj.get("data") or {}).get("list") or [])`。

## 3. 本 Skill 使用的工具与字段映射

| 工具 | 用途 | 关键字段 |
|---|---|---|
| `order-list` | 历史订单 | `data.list[].{orderId, orderType, createTime, beType, beCode, storeCode, storeName, orderStatus, orderProductList[{productCode, productName, quantity, comboItemList[]}], realTotalAmount}` |
| `list-nutrition-foods` | 营养表 | `productName` → `energyKcal`（另有 `protein/fat/carbohydrate/sodium/calcium`） |
| `campaign-calendar` | 活动日历 | markdown 中的日期/标题/介绍；支持 `specifiedDate`（`yyyy-MM-dd`）查指定日 |
| `query-my-coupons` | 我的券 | 无券时「暂无可用优惠券」 |
| `available-coupons` | 可领券 | 「- 优惠券标题：xxx」——解析成**券名**，供尾声页逐条列出 |
| `query-my-account` | 积分账户 | 可用/累计/已用/即将过期，报告尾声页展示（可选，拿不到就不显示） |
| `query-meal-detail` | 当前菜单价 | 仅 `--menu-prices` 时调用，用于回填单品价（未命中的仍走均摊） |

> 尚未接入但对年度报告有价值：`query-my-prizes`（抽奖中奖记录）、
> `mall-order-list`（商城兑换订单）。

## 3.1 单品价格：MCP 不给，只能反推

**`order-list` 不返回单品价**，只有订单总额 `realTotalAmount`。处理策略见 `src/mcd_annual_review/ingest.py`：

1. 默认：按**件数均摊**实付额，保证 `sum(单价 × 数量) == 实付额`（金额守恒）；
2. 可选 `--menu-prices`：用订单自带的 `storeCode + beCode + productCode` 调
   `query-meal-detail` 查当前菜单价回填，未命中的部分仍走均摊；
3. 菜单价合计与实付额不符（用券/会员价/下架品涨价）时**等比缩放**到实付额，
   被缩放的单品降级标记为 `estimated`；
4. `price_stats.estimated_ratio` 会写进 `orders.json`，供报告按「数据诚实红线」标注
   「约 N% 的单品价格按订单实付总额估算」。

> 单位陷阱：菜单接口可能返回「分」。`ingest._pick_price` 用「≥100 视为分」启发式换算，
> 且最终仍被缩放对齐实付额，所以即使猜错也不会让总额失真。

## 4. 归一化结构（orders.json）

`scripts/fetch_orders.py all` 把上述四项解析为统一结构，供 `generate_report.py` 消费。
**字段映射由 `src/mcd_annual_review/ingest.py` 完成**（纯函数，可单测）：

| MCP 原生 | 归一化 | 说明 |
|---|---|---|
| `orderId` | `order_id` | |
| `createTime` | `datetime` | 统一成 `YYYY-MM-DDTHH:MM:SS` |
| `orderType` | `channel` | 仅映射语义明确的值；数字编码留空，不猜 |
| `storeName` | `store` | |
| `orderStatus` | `status` | |
| `storeCode` / `beCode` | `store_code` / `be_code` | 查菜单价用 |
| `orderProductList` | `items[]` | |
| `productName` / `productCode` / `quantity` | `name` / `code` / `qty` | |
| `comboItemList` | `items[].combo` | 套餐子项，用于热量/品类兜底 |
| `realTotalAmount` | `total` | 字符串元 → float |

```json
{
  "generated_at": "ISO 时间",
  "source": "mcd-mcp",
  "demo": false,
  "orders": [ { "order_id","datetime","channel","store","status",
                "store_code","be_code","order_type_raw",
                "items":[{name,code,qty,price,price_source,combo}],"total" } ],
  "nutrition": [ { "productName","energyKcal" } ],
  "campaigns": [ { "date","title","desc" } ],
  "coupons": { "owned": [ "券名…" ], "claimable": [ "券名…" ] },
  "price_stats": { "orders","exact","estimated","orders_scaled","estimated_ratio" }
}
```

> 兜底：即使数据**绕过 ingest 层**直接喂给 `generate_report.py`，`metrics.normalize_orders`
> 也会双读两套字段名，并在单品价全为 0 时按件数分摊（`_ensure_prices`），
> 不会出现「图表清一色归零」。

## 5. 数据诚实红线（受 McEvent Radar 启发，本项目亦遵守）

- 查不到就说查不到：账号无订单时明确显示空态，不编造数据。
- **采集失败不落盘**：网络/HTTP/鉴权失败、JSON-RPC error、返回结构缺失（如 `order-list` 缺 `data`/`list`）、订单全部无法解析时 `fetch_orders.py` 非零退出，不覆盖旧 `orders.json`/`raw_dump.json`；只有真实空账号（`data:{}` 或 `data.list:[]`）才写空订单。生成器同样拒绝用空态覆盖已有报告（除非 `--allow-empty`）。
- 演示数据显式标注：运行在 `sample_orders.json` 上时，报告顶部带「演示数据」水印与徽章，不冒充实时数据。
- 价格/热量以官方返回为准；营养表匹配不到的单品，热量记为 0 并在说明中体现「仅统计可匹配单品」，不臆造。
- Token 只进本机客户端配置，不进仓库、不进生成的 HTML、不进日志。
- **授权只在终端发生。** 报告是静态单文件，没有后端承接凭据；若让用户在网页里填
  Token，凭据只能落在浏览器（localStorage/内存），还要对方域名放开 CORS，
  并且会让「零外链 / 可离线」作废。所以不提供网页内输入 Token 的入口——
  封面只声明「本机生成、未上传」，操作步骤写在空态引导屏（`scene_empty`）。
- 封面**不含任何个人数字**：它是最可能被截图/转发/投屏的一屏，必须是
  「给谁看都安全」的那一屏；数据从第一章才开始出现。

## 6. 调用链：从 MCP 到可视化报告

```
麦当劳 MCP (https://mcp.mcd.cn)
      │  Streamable HTTP + Bearer Token，4 个 Tool
      ▼
scripts/fetch_orders.py                      ← IO 层（只管网络与解析信封）
      │
      ▼
src/mcd_annual_review/ingest.py                     ← 归一层（纯函数）
      │  MCP 字段 → 报告字段；单品价分摊（金额守恒）
      ▼
orders.json  (orders / nutrition / campaigns / coupons / price_stats)
      │
      ├──────────────────────────────────────────────┐
      ▼                                              ▼
src/mcd_annual_review/domain/metrics.py                （未来）web/index.html
      │  纯函数聚合：overview / weekly / categories     读同一份 model JSON
      │  / top_items / time_of_day / weekdays            前端渲染
      │  / persona / highlight / fun / peaks             → 可部署 Vercel
      ▼                                                   / GitHub Pages
model dict  (schema_version = 1.0.0，前后端唯一契约)
      │
      ▼
src/mcd_annual_review/render/                       ← render 层
      theme.py     品牌色 token（暗/亮两套）
      motion.py    装配 assets/deck.css + deck.js（转场 / 计数 / 图表入场 / 配乐）
      charts.py    内联 SVG 图表（自带入场动画钩子）
      media.py     品牌插画（内联 webp data URI，零外链）
      scenes.py    12 屏章节内容
      page.py      组装成单文件 HTML
      │
      ▼
report.html   单文件 / 零外链 / 可离线打开 / 可打印存 PDF
```

**关键设计：`ReportModel`（model dict）是唯一契约。**
后端渲染与前端渲染吃同一份 JSON，因此「Python 出单文件 HTML」与
「静态站前端渲染」不会出现两套算法、两份结果。

## 7. 与 MCP 无关的工程约束（同样重要）

| 约束 | 落地方式 |
|---|---|
| 不引入第三方依赖 | 纯 Python 标准库；前端零库零 CDN |
| 产物单文件可离线 | CSS/JS 全内联，图表与插画全部内联 SVG |
| 动效可降级 | 遵循 `prefers-reduced-motion`，另提供「省电模式」开关 |
| 动画层与数据层解耦 | 动效只读 DOM 的 `data-*` 契约，不认识订单/热量等业务概念 |
| 主题可替换 | 全部颜色走 CSS 变量，`render/theme.py` 一处改色全局生效 |

