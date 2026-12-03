# HKERM V1.3 | 42 研究赛道 + Rotation Map First

## 部署
以 main 的 commit `b338e8a5cf80523dd02f0faa83d9ed459fc06e11` 为核对基准。解压本增量包，一次上传 `app.py`（覆盖）与 `hkerm_groups.py`（新增），并可同步上传 `RESEARCH_GROUPS.csv`、`README_V1.3.md`、`tests/` 下两份测试。原 GitHub 仓库其余文件不动。不要删除或覆盖 data/、update_hk_data.py、HK_DATA_SYNC_MANIFEST.json、.github/workflows/、hkerm_rotation.py 或 requirements。无需手动运行行情 Action。Streamlit 使用原仓库数据重新计算；若仍显示旧页面可 Reboot 一次。

## 分类
底层 80 个赛道、581 只股票、13 大行业不变。默认研究视图将底层赛道无重叠地合为 42 组；侧栏切换 80 原赛道。`RESEARCH_GROUPS.csv` 列出完整交叉映射与固定母池股票数（非当日有效行情数）。组别为研究分类建议，按相近产业/商业模式归并，不是经过收益最优化的分类，也不改变个股原始归属。各组固定母池 3–48 只股票，实际可用数取决于日期、停牌和观察周期。

## 计算
保持 HSCI、SMA(10/30/9)、期初市值权重和原数据供应商。中粒度模式从实际个股端点收盘价和期初市值计算 1/5/20/60 日加权收益、广度及最大市值权重；不把原赛道收益简单平均。原预计算固定周期的跳变过滤口径不变；其他周期沿用原函数的 >35% 日跳变过滤。由于没有打包范围之前的期初市值，合并视图早期相应窗口为空；原分类模式保留已有预计算历史。日收益链不跨缺口填充；SMA坐标仍须连续38个有效观察点（合并视图第一个可用日收益需要两个已观察价格日期）。

## 页面
Rotation map 第一栏、Market overview 第二栏。地图 Stage 只展示 Leading / Weakening / Improving / Lagging（中文领先/减弱/改善/落后）。公司名在原生 Streamlit LinkColumn 中点击进入对应 TradingView 港股页面；链接使用浏览器片段保存名称，原始下载 CSV 仍保留股票名称。保留原表格排序及成分股原分类。默认图上8个赛道、Tail 4，其他展示逻辑保持不变。

## 测试与限制
app.py 原始 SHA 与 GitHub 最新版本匹配，hkerm_rotation.py 未改动。3 项新算法测试与中英文/原粒度三组模拟 Streamlit 页面测试通过。页面测试使用根据实际母池各赛道股票数量生成的合成行情（581只、110个交易日）；非真实市场行情。当前环境未能加载最新线上压缩行情表或实际启动 Streamlit 浏览器，线上公司链接点击和真实行情运行需部署后核实；GitHub 写入权限未开放。数据与自动更新文件均不随补丁发布。
