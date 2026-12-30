import os
import pytest
from wuiw.config import get_provider
from wuiw.journalist import _build_prompts
from unittest.mock import patch, MagicMock

def test_v06_anthropic_token_count(mock_anthropic_client, seeded_db):
    with patch.dict(os.environ, {"PROVIDER": "Anthropic"}):
        provider = get_provider()
        text = "summarize me"
        result = provider.summarize(text, "minutes")
    # assert result is (article, "OK", 100, 10)
    assert isinstance(result[0], dict)
    assert result[1] == "OK"
    assert result[2] == 100
    assert result[3] == 10

@pytest.mark.skip(reason="not developing openai client now")
def test_v06_openai_token_count(mock_openai_client):
    with patch.dict(os.environ, {"PROVIDER": "OpenAI"}):
        provider = get_provider()
        text = "summarize me"
        result = provider.summarize(text, "minutes")
    # assert result is (article, "OK", 100, 10)
    assert isinstance(result[0], dict)
    assert result[1] == "OK"
    assert result[2] == 100
    assert result[3] == 10

def test_v06_anthropic_fail(seeded_db):
    with patch("wuiw.journalist.Anthropic") as mock_anthropic:
        mock_client = MagicMock()
        mock_anthropic.return_value = mock_client
        mock_response = MagicMock()
        mock_response.usage.input_tokens = None
        mock_response.usage.output_tokens = None
        mock_response.content[0].text = None
        mock_client.messages.create.return_value = mock_response
        mock_client.messages.create.side_effect = Exception("API error")
        with patch.dict(os.environ, {"PROVIDER": "Anthropic"}):
            provider = get_provider()
            text = "summarize me"
            result = provider.summarize(text, "minutes")
        
        assert result[0] is None
        assert result[1] == "FAIL"
        assert result[2] is None
        assert result[3] is None

def test_v09_build_prompts(seeded_db):
    system, examples = _build_prompts("minutes")
    assert system !=0
    assert examples !=0

@pytest.mark.parametrize("meeting_type", ["regular_meeting", "default", "donor_shmoozing"])
def test_v11_meetings_map_to_default(meeting_type):
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = []
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor
    with patch("wuiw.journalist.get_db_connection", return_value=mock_conn):
        _build_prompts("agenda", meeting_type=meeting_type)

    # first execute() call is the system_prompts query
    args, _ = mock_cursor.execute.call_args_list[0]
    assert args[1] == ("agenda", "default")

@pytest.mark.parametrize("meeting_type", ["regular_meeting", "default", "special_meeting", "public_hearing"])
def test_v11_minutes_type_maps_to_default(meeting_type):
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = []
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor
    with patch("wuiw.journalist.get_db_connection", return_value=mock_conn):
        _build_prompts("minutes", meeting_type=meeting_type)

    # first execute() call is the system_prompts query
    args, _ = mock_cursor.execute.call_args_list[0]
    assert args[1] == ("minutes", "default")

def test_v11_agenda_type_maps_to_special_meeting():
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = []
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor
    with patch("wuiw.journalist.get_db_connection", return_value=mock_conn):
        _build_prompts("agenda", meeting_type="special_meeting")

    # first execute() call is the system_prompts query
    args, _ = mock_cursor.execute.call_args_list[0]
    assert args[1] == ("agenda", "special_meeting")

def test_v11_build_prompts_raises_ValueError(seeded_db):
    """give _build_prompts a missing doc_type and it raises a valueerror"""
    with pytest.raises(ValueError):
        _build_prompts("tax_document")

def test_v11_provider_returns_none_with_bad_doc_type(seeded_db):
    """if bad doc type, _build_prompts raises ValueError and then provider should return None with correct data shape"""
    provider = get_provider()

    result = provider.summarize("blah blah blah", "tax_document")

    assert result == (None, "FAIL", None, None) # TODO, may need a test/check on record ai data to see if None type in token count spots breaks anything
    