from app.agents.bunjang_agent import BunjangAgent
from app.agents.dover_london_agent import DoverLondonAgent
from app.agents.dover_ny_agent import DoverNyAgent
from app.agents.empty_agent import EmptyAgent
from app.agents.blendmarket_agent import BlendMarketAgent
from app.agents.kind_agent import KindAgent
from app.agents.mercari_agent import MercariAgent
from app.agents.palette_agent import PaletteAgent
from app.agents.roadsign_agent import RoadSignAgent


def default_agents() -> dict[str, object]:
    return {
        "bunjang": BunjangAgent(),
        "mercari": MercariAgent(),
        "dover_london": DoverLondonAgent(),
        "dover_ny": DoverNyAgent(),
        "roadsign": RoadSignAgent(),
        "palette": PaletteAgent(),
        "blendmarket": BlendMarketAgent(),
        "empty": EmptyAgent(),
        "kind": KindAgent(),
    }
