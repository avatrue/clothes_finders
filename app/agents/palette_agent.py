from __future__ import annotations

from app.agents.shopify_pixel_meta_agent import ShopifyPixelMetaAgent


class PaletteAgent(ShopifyPixelMetaAgent):
    source = "palette"
    default_url = "https://palette-art-alive.jp/ko/collections/oscar-ouyang"
