from typing import Annotated, Optional

from langchain_core.tools import tool

from tradingagents.dataflows.interface import route_to_vendor


@tool
def get_macro_data(
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format"],
    look_back_days: Annotated[Optional[int], "Days to look back; omit to use the default"] = None,
    series: Annotated[Optional[str], "Optional comma-separated FRED series ids"] = None,
) -> str:
    """
    Retrieve macro-economic indicators from configured macro data vendors.

    FRED observations are release-lagged macro data, not real-time market
    quotes. Use the observation date in the returned table as the timestamp.
    """
    return route_to_vendor("get_macro_data", curr_date, look_back_days, series)

