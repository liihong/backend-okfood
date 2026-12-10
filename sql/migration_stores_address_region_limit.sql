-- 门店：小程序选收货地址是否必须落在地图圈定的配送片区内
-- 默认 1=限制（现网行为）；0=不限制，圈外地址片区记为未分配
-- 启动时 schema_patches.ensure_store_address_region_limit_schema 会幂等补列

ALTER TABLE `stores`
  ADD COLUMN `address_region_limit_enabled` TINYINT(1) NOT NULL DEFAULT 1
  COMMENT '1=选地址必须在配送片区内；0=不限制'
  AFTER `sf_merge_same_address_push`;
