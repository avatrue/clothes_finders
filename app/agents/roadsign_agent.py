from __future__ import annotations

from app.agents.shopify_pixel_meta_agent import ShopifyPixelMetaAgent


class RoadSignAgent(ShopifyPixelMetaAgent):
    source = "roadsign"
    default_url = "https://road-sign.com/en-in/collections/oscar-ouyang"
