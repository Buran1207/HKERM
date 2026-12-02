# HKERM V1.2 — USERM SMA(10/30/9) 与 StockCharts 风格轮动地图

## 1. 升级边界

- 依据 USERM V1.5 `SMA10_30_9` 公开近似公式，替换旧对数 EMA14/36 + 5 日变化坐标。
- 恒生综合指数 HSCI 保持为统一基准，仍从 `data/benchmark.csv` 读取，不能以 HSI 等其他指数替代。
- 固定研究池 581 只、13 大行业、80 个细分赛道；成员关系和分类完全沿用原表。
- 不改市值加权、股本代理、原始未复权收盘价、成交额、收益计算、数据字段、定时更新和数据源。新增个股日行情来自 HKEX Daily Quotations，HSCI 来自原 124.HSCI 指数接口。股本仍为最近已知历史市值/价格反推值；后续市值代理 = 收盘价 × 最近已知股本。

## 2. 核心公式

原始 `sector_daily.csv.gz` 的 `ret_1` 为赛道期初市值代理加权日度原始价格收益。用原收益逐日连乘：

```
SectorIndex[t] = SectorIndex[t-1] * (1 + ret_1[t])
RS[t] = SectorIndex[t] / HSCI_Close[t]
X[t] = 100 * SMA(RS, 10)[t] / SMA(RS, 30)[t]
Y[t] = 100 * X[t] / SMA(X, 9)[t]
```

SMA 均使用含当日的完整尾随窗口，分别要求 10、30、9 个有效观测值。X 最早在第 30 个观测点有效；完整 X、Y 最早在第 38 个连续有效观测点有效。采用共同初始基期或每段归一化 RS=1，初始常数不会改变 SMA 比值。缺失赛道收益或缺失/无效 HSCI 收盘价不填充，不跨缺口连乘；新连续片段重新预热。所有数据仅使用研究日及此前可用观察值。

### 四象限

| 象限 | 条件 | 含义 |
|---|---|---|
| Leading / 领先强化 | X≥100, Y≥100 | 近期相对趋势较强，且相对于自身近期均值改善 |
| Weakening / 领先减弱 | X≥100, Y<100 | 相对趋势较强，动量减弱 |
| Improving / 落后改善 | X<100, Y≥100 | 相对趋势偏弱，动量改善 |
| Lagging / 落后持续 | X<100, Y<100 | 相对趋势偏弱，动量减弱 |

X/Y 是无量纲指标而非绝对收益或资金流。Y=101 表示 X 比自身最近 9 日 SMA 高 1%，不表示 5 日收益率，也不表示赛道上涨 1%。

## 3. StockCharts 风格地图

- 日线，每个点代表实际交易日；横、纵中性线均为 100。
- 左上蓝、右上绿、右下黄、左下红的淡色背景；轨迹和最新端点以当前象限着色。终点用大圆点和赛道名称，历史节点为小圆点；鼠标悬停显示日期、坐标及名称。
- Tail Length 默认 4（4 个历史点 + 最新点），范围 1–40。缺少连续有效坐标时缩短轨迹，不跨缺口连接。选定研究日没有坐标不显示旧坐标。
- 默认显示当前筛选及排名前 8 个有效赛道，可自行选择任意/全部有效赛道；关闭终点标签可减少拥挤。左侧行业及最低有效股数筛选继续生效，最低股数设为 1 可纳入单股赛道。缺少有效收益或预热历史的赛道不强行绘图。
- 上方 HSCI 最近 3 个自然月仅为展示区间；完整历史参与 SMA 计算。滚轮缩放、拖动缩放，双击还原。
- 参照上传的 USERM V1.5 `app.py` 及 USERM 仓库 `userm/rrg.py`、`userm/ui.py` 实现。SMA10/30/9 为公开透明近似算法，不是 StockCharts 专有 JdK RS-Ratio / RS-Momentum 的精确实现。

## 4. 观察周期与原有排名（不变）

1–60 个交易日观察周期滑块影响赛道收益、超额、排名、广度及成分股展示，RRG SMA 参数固定不变。筛选和默认显示名单可能随排名改变，但同一赛道、同一研究日的 X/Y 不变。

1/5/20/60 个交易日使用原预计算 `ret_h`、`excess_h`、`n_h`、`breadth_h`、`concentration_h`、`hsciret_h`。其他周期使用原始收盘价和窗口期初市值代理，剔除窗口内单日原始价格变动绝对值 >35% 的异常股票；不修改这两套原始算法。

```
stock_return_i = P_i[t] / P_i[t-h] - 1
weight_i = (P_i[t-h] * Shares_i[t-h]) / sum(P_j[t-h] * Shares_j[t-h])
sector_return = sum(weight_i * stock_return_i)
sector_excess = sector_return - (HSCI_Close[t] / HSCI_Close[t-h] - 1)
```

广度和集中度口径、研究日历及 TradingView 个股链接均保留。周末/假日回到此前最近交易日。固定研究池回看历史，不等于历史实际成分；原始未复权价格和股本代理仍有公司行动与股本变化风险。

## 5. 运行与验证

`app.py` 在加载时基于当前数据计算完整 SMA 历史，方法版本加入 RRG 缓存键；数据缓存继续依据五个原始数据文件的修改时间更新。`update_hk_data.py` 无须改变，仍使用同一 `rrg_coordinates` 函数签名验证新数据。既有清单中上次运行的 RRG 数量统计会在下次实际写入数据时刷新，不影响网页当前坐标。

本包为覆盖式增量更新，不能使用旧数据覆盖线上 `data/`。原工作流及数据源不变。真实生产网页、最新在线数据完整执行仍需部署后验收。

参考：
- [StockCharts RRG Charts](https://help.stockcharts.com/charts-and-tools/other-charting-tools/rrg-charts)
- [StockCharts Relative Rotation Graphs](https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-types/relative-rotation-graphs-rrg-charts)
