import pandas as pd
import pytest

from cli.main import extract_content_string


@pytest.mark.unit
def test_extract_content_string_handles_dataframe_without_truth_value_error():
    frame = pd.DataFrame({"Close": [1.0, 2.0]})

    text = extract_content_string(frame)

    assert "Close" in text
    assert "1.0" in text


@pytest.mark.unit
def test_extract_content_string_handles_empty_dataframe_as_empty():
    assert extract_content_string(pd.DataFrame()) is None


@pytest.mark.unit
def test_extract_content_string_handles_series_without_truth_value_error():
    series = pd.Series([1, 2], name="volume")

    text = extract_content_string(series)

    assert "volume" in text
