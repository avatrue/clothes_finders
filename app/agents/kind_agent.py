from __future__ import annotations

from app.agents.shopify_pixel_meta_agent import ShopifyPixelMetaAgent


class KindAgent(ShopifyPixelMetaAgent):
    source = "kind"
    default_url = "https://shop.kind.co.jp/collections/vendors?q=joone%20joonam"
