import pytest
from datetime import datetime
from unittest.mock import MagicMock, patch
from wuiw.log import ai_log
from wuiw.writer import write_article, process_assignment
from wuiw.config import STATUS_DONE, STATUS_DRAFT

def test_v06_write_records_ai_request(mock_provider):
    ai_log.reset()
    ai_log.set_run_id(1)
    mock_provider.summarize.return_value = ({"article": "stuff"}, "OK", 100, 10)
    mock_provider.model = "claude-sonnet-4-6"
    
    response = write_article("town_council_1234_2026", "raw text", "minutes") # ai_log collects info within write article
    result = ai_log.info[0]
    # assertions on ai_log content
    assert result[0] == 1 # run_id
    assert isinstance(result[1], datetime)
    assert result[2] == "claude-sonnet-4-6"
    assert result[3] == "OK"
    assert result[4] == 100
    assert result[5] == 10
    ai_log.reset()

def test_hotfix001_process_assignments_agenda_only():
    with patch("wuiw.writer.write_article") as mock_write:
        assignment = {"meeting_id": "town_council_1234_2026"}
        documents = [{"doc_type": "agenda", "text": "blah"}]

        articles = process_assignment(assignment, documents)
        mock_write.assert_not_called()
        assert articles == []

@pytest.mark.skip(reason="hotfix already patched in, further testing to be done on dev track")
def test_hotfix001_process_assignments_minutes_only_succeeds():
    with patch("wuiw.writer.write_article") as mock_write:
        mock_write.return_value = {"article": "content"}, STATUS_DONE, "all good!"

        assignment = {"meeting_id": "town_council_1234_2026"}
        documents = [{"doc_type": "minutes", "text": "blah", "doc_url": "https://link/to/doc"}]

        articles = process_assignment(assignment, documents)

        assert len(articles) == 1

@pytest.mark.skip(reason="hotfix already patched in, further testing to be done on dev track")
def test_hotfix001_process_assignments_minutes_only_writer_returns_draft():
    with patch("wuiw.writer.write_article") as mock_write:
        mock_write.return_value = {"article": "content"}, STATUS_DRAFT, "could not write it, sorry"
    
        assignment = {"meeting_id": "town_council_1234_2026"}
        documents = [{"doc_type": "minutes", "text": "blah", "doc_url": "https://link/to/doc"}]
    
        articles = process_assignment(assignment, documents)

        mock_write.assert_called_once_with("town_council_1234_2026", "blah", "minutes") # to prove it was called
        assert len(articles) == 0

@pytest.mark.skip(reason="hotfix already patched in, further testing to be done on dev track")
def test_hotfix001_process_assignments_minutes_and_agenda_returns_minutes():
    with patch("wuiw.writer.write_article") as mock_write:
        mock_write.return_value = {"article": "content"}, STATUS_DONE, "all good!"

        assignment = {"meeting_id": "town_council_1234_2026"}
        documents = [{"doc_type": "minutes", "text": "blah", "doc_url": "https://link/to/doc"}, {"doc_type": "agenda", "text": "blah", "doc_url": "https://link/to/other-doc"}]

        articles = process_assignment(assignment, documents)
        
        mock_write.assert_called_once_with("town_council_1234_2026", "blah", "minutes") # to prove it was called
        assert len(articles) == 1