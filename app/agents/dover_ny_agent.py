from __future__ import annotations

from app.agents.shopify_pixel_meta_agent import ShopifyPixelMetaAgent


class DoverNyAgent(ShopifyPixelMetaAgent):
    source = "dover_ny"
    default_url = "https://shop-us.doverstreetmarket.com/search?q=oscar%20ouyang"
    query_param = "q"
