from __future__ import annotations

from app.agents.shopify_pixel_meta_agent import ShopifyPixelMetaAgent


class DoverLondonAgent(ShopifyPixelMetaAgent):
    source = "dover_london"
    default_url = "https://shop.doverstreetmarket.com/search?q=oscar%20ouyang"
    query_param = "q"
