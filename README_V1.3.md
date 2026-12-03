# HKERM V1.4 | 42 Research Sectors

## 部署
解压本增量包，将其中的文件上传至 HKERM GitHub 仓库根目录，覆盖同名文件，保留目录结构。不要覆盖 data/、update_hk_data.py、HK_DATA_SYNC_MANIFEST.json、.github/workflows/、hkerm_rotation.py 或 requirements。无需手动运行行情 Action。Streamlit 读取现有数据库重新计算；若代码部署后未刷新，可 Reboot 一次。

## 分类与计算
全站统一使用13个一级行业、42个研究赛道和581只固定研究股票。`RESEARCH_GROUPS.csv` 列出42个赛道及固定母池股票数（非当日有效数）。每个赛道以个股实际起止收盘价、窗口期初市值加权计算收益；1/5/20/60日使用准确端点，其他周期额外过滤窗口内绝对日跳变超过35%的股票。早期缺乏起始行情时保持空值。HSCI、SMA(10/30/9)、数据源及每日更新保持不变。

## 页面
Rotation map 为首页，Market overview 第二栏；Stage 显示 Leading / Weakening / Improving / Lagging；成分股公司名可点击进入 TradingView。保留日期、观察周期、行业、最低有效股票数与轨迹长度筛选，表格及下载 CSV 统一使用研究赛道分类。

## 验证边界
本次仅调整分类展示及相关输出字段，不改变42赛道成员映射或收益公式。离线测试使用合成行情，真实线上运行与公司名称点击仍需部署验收。底层行情数据库、更新程序和生产字段结构不随本包发布。
