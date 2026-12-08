-- sql_query 工具的演示仓库表，建在联调库（agent_platform_dev）里，幂等可重跑。
-- 演示 case（审查 ALTER TABLE ads_daily DROP COLUMN conversions）查的就是这两张真表。
CREATE TABLE IF NOT EXISTS ads_daily (
  dt          date         NOT NULL COMMENT '日期',
  channel     varchar(32)  NOT NULL COMMENT '投放渠道',
  cost        decimal(12,2) NOT NULL COMMENT '花费',
  impressions bigint       NOT NULL COMMENT '曝光量',
  conversions bigint       NOT NULL COMMENT '转化数（ROI 口径基础字段）',
  PRIMARY KEY (dt, channel)
) COMMENT='投放日报（演示）';

INSERT IGNORE INTO ads_daily VALUES
 ('2026-08-18','抖音',52000,1800000,4300),('2026-08-18','微信',31000,900000,1900),
 ('2026-08-19','抖音',54800,1850000,4550),('2026-08-19','微信',29500,880000,1750),
 ('2026-08-20','抖音',51200,1760000,4120),('2026-08-20','微信',33000,950000,2050);

CREATE TABLE IF NOT EXISTS user_profile (
  user_id     varchar(32) NOT NULL PRIMARY KEY,
  city        varchar(32),
  device      varchar(16),
  register_dt date
) COMMENT='用户画像（演示）';

INSERT IGNORE INTO user_profile VALUES
 ('u001','上海','ios','2026-06-01'),('u002','北京','android','2026-07-12');
