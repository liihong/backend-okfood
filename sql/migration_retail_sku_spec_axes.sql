-- 商城 SKU：可选颜色、尺码。都为空时仍只用 spec_label，现有商品不受影响。
-- 启动时 app.db.schema_patches.ensure_retail_sku_spec_axes_schema 会幂等补列；本文件供手工执行。

ALTER TABLE `store_retail_products`
  ADD COLUMN `spec_color` VARCHAR(32) NULL
    COMMENT '颜色；空则仍只用规格名'
    AFTER `spec_label`;

ALTER TABLE `store_retail_products`
  ADD COLUMN `spec_size` VARCHAR(32) NULL
    COMMENT '尺码；空则仍只用规格名'
    AFTER `spec_color`;
