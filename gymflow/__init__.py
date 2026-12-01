"""gymflow —— 记录健身房实时人数的采集器。

模块划分：
  config     配置
  db         SQLite 存储
  providers  数据源（http_api 真实接口 / mock 模拟）
  collector  采集一次
  scheduler  定时采集
  stats      统计报表
  export     CSV 导出
  webapp     本地看板
"""

__version__ = "0.1.0"
