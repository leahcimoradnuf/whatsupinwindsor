import time
import os
import pytest
import psycopg2.extras
from datetime import datetime
from unittest.mock import MagicMock, patch
from wuiw.editor import assign, update_status, save_assignments, open_intake, close_intake, save_ai_log, save_civic_log, send_alert, update_article, save_articles, record_document_count, handle_assignment, _assignment_status, _get_document_statuses, DEAD
from wuiw.config import STATUS_PENDING, STATUS_ASSIGNED, STATUS_COMPLETE, STATUS_FAILED, PROVIDER, STATUS_REPORTING, STATUS_DRAFT, STATUS_DONE, STATUS_PARTIAL, STATUS_ZERO
from tests.seed import SeedData, seed_test_db
from wuiw.log import ai_log, civic_log

def test_db_fixture(db_conn):
    cur = db_conn.cursor()
    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
    tables = [row[0] for row in cur.fetchall()]
    assert "assignments" in tables
    assert "articles" in tables

def test_v03_update_status(editor_db):
    update_status("town_council_1263_2026", STATUS_ASSIGNED)    
    cur = editor_db.cursor()
    cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    result = cur.fetchone()

    assert result[0] == STATUS_ASSIGNED

def test_v03_update_status_with_error(editor_db):
    update_status("town_council_1263_2026", STATUS_FAILED, "non-200 materials page response")
    cur = editor_db.cursor()
    cur.execute("SELECT error_message FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    first_result = cur.fetchone()

    # error message is updated
    assert first_result[0] == "non-200 materials page response"

    # error message is cleared when new status with error_message=None is written
    update_status("town_council_1263_2026", STATUS_COMPLETE)
    cur.execute("SELECT error_message FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    second_result = cur.fetchone()

    assert second_result[0] is None

def test_v03_save_new_assignments(editor_db):
    data = SeedData()
    new_assignments = data.assignments

    save_assignments(new_assignments)
    cur = editor_db.cursor()
    cur.execute("SELECT meeting_id FROM assignments")
    result = cur.fetchall()

    assert len(result) == 2 # 3 would mean there's a duplicate

    cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    assert cur.fetchone()[0] == "pending"

    cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", ("town_council_1265_2026",))
    assert cur.fetchone()[0] == "pending"

def test_v03_save_new_material_resets_status(editor_db):
    new_assignments = [
        {
            "meeting_id": "town_council_1263_2026",
            "meeting_type": "Regular Meeting",
            "body": "Town Council",
            "published_date": "2026-01-20",
            "materials": "/link/to/new/html"
        }
    ]
    # make the status 'assigned'
    update_status("town_council_1263_2026", STATUS_COMPLETE)
    cur = editor_db.cursor()
    cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    assert cur.fetchone()[0] == "complete"

    # save the assignment with a new materials link
    save_assignments(new_assignments)
    cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    assert cur.fetchone()[0] == "pending"

def test_v03_unchanged_assignment_preserves_status(editor_db):
    # set status to complete
    update_status("town_council_1263_2026", STATUS_COMPLETE)
    data = SeedData()
    identical_assignment = data.assignments[1]
    
    # save identical data
    save_assignments([identical_assignment])
    
    cur = editor_db.cursor()
    cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", ("town_council_1263_2026",))
    assert cur.fetchone()[0] == "complete"

def test_v06_open_valid_entry(editor_db):
    start = datetime.now()
    result = open_intake(start)
    cur = editor_db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cur.execute("SELECT * FROM intake_records;")
    rows = cur.fetchall()
    cur.close()

    # test for started row with only start time
    assert result == 1
    assert len(rows) == 1
    row = rows[0]
    assert row["run_started_at"] == start
    assert row["run_completed_at"] == None
    assert row["status"] == None
    assert row["new_assignments"] == None
    assert row["failed_assignments"] == None
    assert row["error_message"] == None

def test_v06_close_valid_entry(editor_db):
    start = datetime.now()
    run_id = open_intake(start)
    end = datetime.now()
    close_intake(run_id, end, STATUS_COMPLETE, 3, 0)
    cur = editor_db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cur.execute("SELECT * FROM intake_records;")
    rows = cur.fetchall()
    cur.close()

    # test for only one row with populated data
    assert len(rows) == 1
    row = rows[0]
    assert row["run_started_at"] == start
    assert row["run_completed_at"] == end
    assert row["status"] == STATUS_COMPLETE
    assert row["new_assignments"] == 3
    assert row["failed_assignments"] == 0
    assert row["error_message"] == None

def test_v06_write_http_request_logs(editor_db):
    """test that ai_log and civic_log data are written to the database by save_civic_log and save_ai_log"""
    start = datetime.now()
    run_id = open_intake(start)
    ai_log.reset()
    ai_log.set_run_id(1)
    ai_log.record(datetime.now(), PROVIDER, "OK", 1000, 100)
    ai_log.record(datetime.now(), PROVIDER, "OK", 2000, 100)
    ai_log.record(datetime.now(), PROVIDER, "FAIL", None, None)

    civic_log.reset()
    civic_log.set_run_id(1)
    civic_log.record(datetime.now(), "http://link/to/stuff", 200)
    civic_log.record(datetime.now(), "http://broken/link/to/stuff", 404)

    save_ai_log(ai_log.info)
    save_civic_log(civic_log.info)

    cur = editor_db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cur.execute("""SELECT * FROM ai_requests""")
    ai_result = cur.fetchall()
    cur.execute("""SELECT * FROM civic_requests""")
    civic_result = cur.fetchall()
    cur.close()

    for entry in [ai_result[0], civic_result[0]]:
        assert isinstance(entry["timestamp"], datetime)

    assert ai_result[1]["provider"] == "Anthropic"
    assert ai_result[1]["status"] == "OK"
    assert ai_result[1]["input_tokens"] == 2000
    assert ai_result[1]["output_tokens"] == 100
    assert ai_result[2]["status"] == "FAIL"
    assert ai_result[2]["input_tokens"] is None

    assert civic_result[0]["url"] == "http://link/to/stuff"
    assert civic_result[0]["response_status"] == 200
    assert civic_result[1]["response_status"] == 404

def test_v06_send_alert(no_sleep_till_brooklyn):
    with patch("wuiw.editor.smtplib.SMTP_SSL") as mock_smtp:
        mock_server = MagicMock()
        mock_smtp.return_value.__enter__ = MagicMock(return_value=mock_server)
        mock_smtp.return_value.__exit__ = MagicMock(return_value=False)
        
        send_alert("test error")
        
        mock_server.login.assert_called_once()
        mock_server.sendmail.assert_called_once()

def test_v07_update_article_pipe(admin_client, seeded_db, edit_seeded):
    # Check seeded headline
    cur = seeded_db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cur.execute("""SELECT summary FROM articles
                WHERE meeting_id = %s
                """, ("town_council_1263_2026",))
    selection = cur.fetchone()
    assert selection["summary"]["headline"] == "Town Council Approves $400k Bond and Settles Lawsuit"

    # verify seeded article has an unresolved error
    # Verify error status is resolved
    cur.execute("""SELECT resolved FROM error_reports
                WHERE meeting_id = %s
                """, ("town_council_1263_2026",))
    status = cur.fetchone()
    assert status["resolved"] == False

    # Make the update
    response = admin_client.post("/admin/articles/town_council_1263_2026", data=edit_seeded)
    assert response.status_code == 302
    
    # Verify the edited headline        
    cur.execute("""SELECT summary FROM articles
                WHERE meeting_id = %s
                """, ("town_council_1263_2026",))
    selection = cur.fetchone()
    assert selection["summary"]["headline"] == "Town Council Approves $400k Bond, Settles Suit, and Files TPS Reports"

    # Verify error status is resolved
    cur.execute("""SELECT resolved FROM error_reports
                WHERE meeting_id = %s
                """, ("town_council_1263_2026",))
    status = cur.fetchone()
    assert status["resolved"] == True

@pytest.mark.skip(reason="never meant to deploy")
def test_v11_initial_article_save(editor_db):
    """Test that save_articles() with initial_save=True flag inserts a row into the articles table"""
    save_articles(initial_save=True, id="town_council_1234_2026", doc_type="agenda")
    cur = editor_db.cursor()
    cur.execute("""SELECT doc_type FROM articles WHERE meeting_id = %s""", ("town_council_1234_2026",))
    assert cur.fetchone()[0] == "agenda"

    cur.execute("""SELECT status FROM articles WHERE meeting_id = %s""", ("town_council_1234_2026",))
    assert cur.fetchone()[0] == STATUS_REPORTING

def test_v11_save_articles(editor_db):
    """Save a new article after initial save has created row"""
    data = SeedData()
    save_assignments(data.assignments)
    assign()
    articles = data.articles + [({"meeting_id": "town_council_1265_2026", "doc_type": "agenda"}, STATUS_DRAFT, "error", "http://link/")]
    save_articles(articles)

    cur = editor_db.cursor()
    cur.execute("""SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s""", ("town_council_1265_2026", "agenda"))
    result = cur.fetchone()
    assert result[0] == STATUS_DRAFT

    cur.execute("""SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s""", ("town_council_1265_2026", "minutes"))
    result = cur.fetchone()
    assert result[0] == STATUS_DONE

    cur.execute("""SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s""", ("town_council_1265_2026", "voting_grid"))
    result = cur.fetchone()
    assert result[0] == STATUS_REPORTING

def test_v11_record_document_status(editor_db):
    record_document_count("town_council_1265_2026", 0, 0)
    cur = editor_db.cursor()
    cur.execute("""SELECT documents_available, documents_summarized, status FROM assignments
                WHERE meeting_id = %s""", ("town_council_1265_2026",)
                )
    result = cur.fetchone()
    assert result[0] == 0
    assert result[1] == 0
    assert result[2] == "partial"

    record_document_count("town_council_1265_2026", 3, 2)
    cur.execute("""SELECT documents_available, documents_summarized, status FROM assignments
                WHERE meeting_id = %s""", ("town_council_1265_2026",)
                )
    result = cur.fetchone()
    assert result[0] == 3
    assert result[1] == 2
    assert result[2] == "partial"

    record_document_count("town_council_1265_2026", 3, 3)
    cur.execute("""SELECT documents_available, documents_summarized, status FROM assignments
                WHERE meeting_id = %s""", ("town_council_1265_2026",)
                )
    result = cur.fetchone()
    assert result[0] == 3
    assert result[1] == 3
    assert result[2] == "complete"

def test_v11_assign_doesnt_overwrite_existing(editor_db):
    """Check that an existing assignment is not overwritten when the same meeting_id is on the list
    i.e. an article with STATUS_DONE isn't overwritten to STATUS_REPORTING
    """
    data = SeedData()
    save_assignments(data.assignments)

    cur = editor_db.cursor()
    cur.execute("""SELECT status FROM assignments WHERE meeting_id = %s""", (data.assignments[0]["meeting_id"],))
    assert cur.fetchone()[0] == STATUS_PENDING

    # articles are already in the seeded db, so status should already be pending
    cur.execute("SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s", (data.assignments[0]["meeting_id"], "minutes"))
    assert cur.fetchone()[0] == STATUS_DONE

    # Now run assign() the first time, note that there really is no situation where an assignment with STATUS_PENDING would already have articles to overwrite. It would only ever be STATUS_PARTIAL in that case
    assign()

    # confirm the assignment status changes to assigned, but the article status remains done
    cur.execute("""SELECT status FROM assignments WHERE meeting_id = %s""", (data.assignments[0]["meeting_id"],))
    assert cur.fetchone()[0] == STATUS_ASSIGNED

    cur.execute("SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s", (data.assignments[0]["meeting_id"], "minutes"))
    assert cur.fetchone()[0] == STATUS_DONE

    # Now though, in this odd test case, expect a row for agenda and voting grid to be generated
    cur.execute("SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s", (data.assignments[0]["meeting_id"], "agenda"))
    assert cur.fetchone()[0] == STATUS_REPORTING

    cur.execute("SELECT status FROM articles WHERE meeting_id = %s AND doc_type = %s", (data.assignments[0]["meeting_id"], "voting_grid"))
    assert cur.fetchone()[0] == STATUS_REPORTING

def test_v11_save_articles_includes_doc_url(editor_db):
    """show that save_articles handles a document url"""
    articles = [({"meeting_id": "town_council_1265_2026", "doc_type": "minutes"}, STATUS_DRAFT, "error", "http://link/to/source/document")]
    save_articles(articles)

    cur = editor_db.cursor()
    cur.execute("SELECT doc_url FROM articles WHERE meeting_id = %s AND doc_type = %s", ("town_council_1265_2026", "minutes"))
    # print(f"Result: {cur.fetchall()}")
    assert cur.fetchone()[0] == "http://link/to/source/document"

def test_hotfix001_assignment_has_no_docs():
    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update:
        mock_fetch.return_value = None, STATUS_FAILED, "document fetching failed", 0

        assignment = {"meeting_id": "town_council_1234_2026",
                      "materials": "https://link/to/empty/materials/page"}

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/empty/materials/page")
        mock_update.assert_called_once_with(
            assignment["meeting_id"], STATUS_PENDING, "document fetching failed"
        )
        assert result == STATUS_PENDING

def test_hotfix001_handle_assignment_agenda_only_stays_pending():
    documents = [{"doc_type": "agenda", "text": "blah"}]
    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 1)
        assignment = {"meeting_id": "town_council_1234_2026",
                      "materials": "https://link/to/materials/page"}

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/materials/page")
        mock_process.assert_not_called()
        mock_save.assert_not_called()
        mock_count.assert_not_called()
        mock_update.assert_called_once_with(
            assignment["meeting_id"], STATUS_PENDING, "waiting for writer-allowed documents"
        )
        assert result == STATUS_PENDING

def test_hotfix001_handle_assignment_w_all_docs_failed_returns_failed():
    documents = [{"doc_type": "minutes", "text": "blah"}]
    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 1)
        mock_process.return_value = []

        assignment = {"meeting_id": "town_council_1234_2026",
                      "materials": "https://link/to/materials/page"}

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/materials/page")
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_not_called()
        mock_count.assert_not_called()
        mock_update.assert_called_once_with(assignment['meeting_id'], STATUS_FAILED, "all writes failed")
        assert result == STATUS_FAILED

@pytest.mark.skip(reason="deprecated, refactor for v1.1 behavior")
def test_hotfix001_handle_assignment_w_minutes_and_agenda_returns_partial():
    assignment = {"meeting_id": "town_council_1234_2026", "materials": "https://link/to/materials/page"}
    documents = [{"doc_type": "minutes", "text": "blah"}, {"doc_type": "agenda", "text": "blah, looking ahead"}]
    article = {
        "meeting_id": "town_council_1234_2026",
        "meeting_date": "2026-12-17",
        "byline": "claude",
        "doc_type": "minutes",
        "summary": "stuff happened"
        }
    articles = [(article, STATUS_DONE, None, "https://link/to/minutes")]

    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count, \
         patch("wuiw.editor._get_document_statuses") as mock_doc_status:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 2)
        mock_process.return_value = articles

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/materials/page")
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_called_once_with(articles)
        mock_count.assert_called_once_with("town_council_1234_2026", 2, 1)
        mock_doc_status.return_value = [STATUS_DONE, STATUS_DRAFT]
        mock_update.assert_called_once_with(assignment['meeting_id'], STATUS_PARTIAL, "deferred doc types=['agenda']")
        assert result == STATUS_PARTIAL

@pytest.mark.skip(reason="deprecated, refactor for v1.1 behavior")
def test_hotfix001_handle_assignment_w_minutes_only_returns_complete():
    assignment = {"meeting_id": "town_council_1234_2026", "materials": "https://link/to/materials/page"}
    documents = [{"doc_type": "minutes", "text": "blah"}]
    article = {
        "meeting_id": "town_council_1234_2026",
        "meeting_date": "2026-12-17",
        "byline": "claude",
        "doc_type": "minutes",
        "summary": "stuff happened"
        }
    articles = [(article, STATUS_DONE, None, "https://link/to/minutes")]

    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 1)
        mock_process.return_value = articles

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/materials/page")
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_called_once_with(articles)
        mock_count.assert_called_once_with("town_council_1234_2026", 1, 1)
        mock_update.assert_called_once_with(assignment['meeting_id'], STATUS_COMPLETE, "allowed document types ['minutes'] summarized")
        assert result == STATUS_COMPLETE

def test_hotfix001_process_assignment_raises_RuntimeError_returns_failed():
    """handle_assignment() should catch the exception"""
    documents = [{"doc_type": "minutes", "text": "blah"}]
    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 1)
        mock_process.side_effect = RuntimeError("API crapped out")

        assignment = {"meeting_id": "town_council_1234_2026",
                      "materials": "https://link/to/materials/page"}

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/materials/page")
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_not_called()
        mock_count.assert_not_called()
        mock_update.assert_called_once_with(assignment['meeting_id'], STATUS_FAILED, "unhandled: RuntimeError: API crapped out")
        assert result == STATUS_FAILED

@pytest.mark.skip(reason="deprecated, refactor for v1.1 behavior")
def test_hotfix001_handle_assignment_processed_less_than_allowed():
    """Cover the case where N documents are on the allowlist but process_assignment returns < N"""
    documents = [{"doc_type": "minutes", "text": "blah"}, {"doc_type": "minutes", "text": "blah blah"}]
    article = {
            "meeting_id": "town_council_1234_2026",
            "meeting_date": "2026-12-17",
            "byline": "claude",
            "doc_type": "minutes",
            "summary": "stuff happened"
            }
    articles = [(article, STATUS_DONE, None, "https://link/to/minutes")]

    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 2)
        mock_process.return_value = articles

        assignment = {"meeting_id": "town_council_1234_2026",
                      "materials": "https://link/to/materials/page"}

        result = handle_assignment(assignment)

        mock_fetch.assert_called_once_with("https://link/to/materials/page")
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_called_once_with(articles)
        mock_count.assert_called_once_with(assignment['meeting_id'], 2, 1)
        mock_update.assert_called_once_with(assignment['meeting_id'], STATUS_PARTIAL, "1 allowed write(s) failed")

@pytest.mark.parametrize(
    "agenda, minutes, expected",
    [
        ("done", "done", STATUS_COMPLETE),
        ("done", "draft", STATUS_PARTIAL),
        ("done", "follow_up", STATUS_PARTIAL),
        ("draft", "follow_up", STATUS_PENDING),
        ("done", "reporting", STATUS_PARTIAL),
        ("zero", "dead_lead", STATUS_FAILED),
        ("done", "dead_lead", STATUS_PARTIAL)
    ]
)
def test_v11_assignment_status_logic(agenda, minutes, expected):
    assert _assignment_status([agenda, minutes]) == expected

def test_v11_handle_assignment_all_docs_available(db_conn):
    """Cover the case of a healthy assignment with all 3 docs available"""
    # Seed db
    seed_assignments = [{
        "meeting_id": "town_council_1234_2026",
        "meeting_type": "regular_meeting",
        "body": "town_council",
        "published_date": "2027-01-01",
        "materials": "https://link/to/materials",
        "last_run_id": None,
        "documents_summarized": 0,
        "documents_available": 0,
        "status": STATUS_PENDING,
        "error_message": None,
        "reviewed": False,
        "published": True
    }]

    seed_articles = [
        ({
            "meeting_id": "town_council_1234_2026",
            "doc_type": "agenda",
            "byline": None,
            "meeting_date": None,
            "summary": None
        }, STATUS_REPORTING, None, None),
        ({
            "meeting_id": "town_council_1234_2026",
            "doc_type": "minutes",
            "byline": None,
            "meeting_date": None,
            "summary": None
        }, STATUS_REPORTING, None, None),
        ({
            "meeting_id": "town_council_1234_2026",
            "doc_type": "voting_grid",
            "byline": None,
            "meeting_date": None,
            "summary": None
        }, STATUS_REPORTING, None, None)
    ]
    
    seed_test_db(db_conn, assignments=seed_assignments, articles=seed_articles) # seeds fresh assignment and article docs

    documents = [{"doc_type": "agenda", "text": "blah"}, 
                 {"doc_type": "minutes", "text": "blah blah"},
                 {"doc_type": "voting_grid", "text": None, "status": STATUS_DONE, "error": None, "doc_url": "http://link/to/votes"}]
    article1 = {
            "meeting_id": "town_council_1234_2026",
            "meeting_date": "2026-12-17",
            "byline": "claude",
            "doc_type": "agenda",
            "summary": {"headline": "stuff will happen"}
            }
    article2 = {
        "meeting_id": "town_council_1234_2026",
        "meeting_date": "2026-12-17",
        "byline": "claude",
        "doc_type": "minutes",
        "summary": {"headline": "stuff happened"}
        }
    article3 = {
        "meeting_id": "town_council_1234_2026",
        "meeting_date": "2026-12-17",
        "byline": None,
        "doc_type": "voting_grid",
        "summary": None
        }
    articles = [(article1, STATUS_DONE, None, "https://link/to/agenda"), (article2, STATUS_DONE, None, "https://link/to/minutes"), (article3, STATUS_DONE, None, "https://link/to/voting_grid")]
    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor._get_document_statuses") as mock_doc_status, \
         patch("wuiw.editor._assignment_status") as mock_assign_status:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 3)
        mock_process.return_value = articles
        mock_doc_status.return_value = [STATUS_DONE, STATUS_DONE]
        mock_assign_status.return_value = STATUS_COMPLETE

        assignment = {
            "meeting_id": "town_council_1234_2026",
            "meeting_type": "regular_meeting",
            "body": "town_council",
            "published_date": "2027-01-01",
            "materials": "https://link/to/materials",
            "last_run_id": 42,
            "documents_summarized": 0,
            "documents_available": 3,
            "status": STATUS_ASSIGNED,
            "error_message": None,
            "reviewed": False,
            "published": True
        }

        run = handle_assignment(assignment)

        mock_fetch.assert_called_once_with(assignment["materials"])
        mock_process.assert_called_once_with(assignment, documents)

        cur = db_conn.cursor()
        # db backed check on doc count
        cur.execute("SELECT documents_available, documents_summarized FROM assignments WHERE meeting_id = %s", (assignment["meeting_id"],))
        assert cur.fetchone() == (3, 3)

        mock_assign_status.assert_called_once_with(mock_doc_status.return_value)

        # db backed check on assignment status
        cur.execute("SELECT status FROM assignments WHERE meeting_id = %s", (assignment["meeting_id"],))
        assert cur.fetchone()[0] == STATUS_COMPLETE

        # db backed check on document status
        cur.execute("SELECT status FROM articles WHERE meeting_id = %s", (assignment["meeting_id"],))
        result = cur.fetchall()
        for status in result:
            assert status[0] == STATUS_DONE # all articles should be done

        cur.execute("SELECT summary FROM articles WHERE meeting_id = %s AND doc_type = 'voting_grid'", (assignment["meeting_id"],))
        assert cur.fetchone()[0] is None # voting grid summary should be Null

        cur.close()

        assert run == STATUS_COMPLETE

def test_v11_handle_assignment_agenda_only(seed_article_status_checks, monkeypatch):
    """cover case where only an agenda is available, no voting grid or minutes yet (STATUS_PARTIAL)"""
    monkeypatch.setattr("wuiw.editor.ALLOW_DOCS_WRITER", ["agenda", "minutes"])
    documents = [{"doc_type": "agenda", "text": "blah"}]
    article = {
            "meeting_id": "town_council_5678_2026",
            "meeting_date": "2026-12-17",
            "byline": "claude",
            "doc_type": "agenda",
            "summary": "stuff will happen"
            }
    articles = [(article, STATUS_DONE, None, "https://link/to/agenda")]
    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 1)
        mock_process.return_value = articles

        assignment = {"meeting_id": "town_council_5678_2026",
                          "materials": "https://link/to/materials/page"}
    
        result = handle_assignment(assignment)
    
        mock_fetch.assert_called_once_with(assignment["materials"])
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_called_once_with(articles)
        mock_count.assert_called_once_with(assignment["meeting_id"], 1, 1)
        mock_update.assert_called_once_with(assignment["meeting_id"], STATUS_PARTIAL, None)

        assert result == STATUS_PARTIAL

def test_v11_handle_assignment_no_voting_grid(seed_article_status_checks, monkeypatch):
    """cover case where agenda and minutes are done, no voting grid exists, and assignment is still complete"""
    monkeypatch.setattr("wuiw.editor.ALLOW_DOCS_WRITER", ["agenda", "minutes"])
    documents = [
        {"doc_type": "agenda", "text": "blah"},
        {"doc_type": "minutes", "text": "blah"}
        ]

    articles = [(
            {
                "meeting_id": "town_council_1265_2026",
                "doc_type": "minutes",
                "byline": "gpt-4o-mini",
                "meeting_date": "2026-01-05",
                "summary": {
                    "meeting_date": "2026-01-05",
                    "headline": "headline",
                    "bullets": ["bullet", "bullet"],
                    "blurb": "blah"
                }
            }, STATUS_DONE, None, "http://link"
        ), ({
            "meeting_id": "town_council_1234_2026",
            "doc_type": "agenda",
            "byline": "gpt-4o-mini",
            "meeting_date": "2026-01-05",
            "summary": {
                "meeting_date": "2026-01-05",
                "headline": "headline",
                "bullets": ["bullet", "bullet"],
                "blurb": "blah"
            }
        }, STATUS_DONE, None, "http://link")]

    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.update_status") as mock_update, \
         patch("wuiw.editor.process_assignment") as mock_process, \
         patch("wuiw.editor.save_articles") as mock_save, \
         patch("wuiw.editor.record_document_count") as mock_count:
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 2)
        mock_process.return_value = articles

        assignment = {"meeting_id": "town_council_5643_2026",
                          "materials": "https://link/to/materials/page"}

        seed_test_db(db_conn, assignments=seed_assignments, articles=seed_articles)
    
        result = handle_assignment(assignment)
    
        mock_fetch.assert_called_once_with(assignment["materials"])
        mock_process.assert_called_once_with(assignment, documents)
        mock_save.assert_called_once_with(articles)
        mock_count.assert_called_once_with(assignment["meeting_id"], 2, 2)
        mock_update.assert_called_once_with(assignment["meeting_id"], STATUS_COMPLETE, None)

        assert result == STATUS_COMPLETE


def test_v11_get_article_status(db_conn):
    """covers case with both required docs and case with one missing"""
    articles = [(
            {
                "meeting_id": "town_council_1265_2026",
                "doc_type": "minutes",
                "byline": "gpt-4o-mini",
                "meeting_date": "2026-01-05",
                "summary": {
                    "meeting_date": "2026-01-05",
                    "headline": "headline",
                    "bullets": ["bullet", "bullet"],
                    "blurb": "blah"
                }
            }, STATUS_DONE, None, "http://link"
        ), ({
            "meeting_id": "town_council_1234_2026",
            "doc_type": "agenda",
            "byline": "gpt-4o-mini",
            "meeting_date": "2026-01-05",
            "summary": {
                "meeting_date": "2026-01-05",
                "headline": "headline",
                "bullets": ["bullet", "bullet"],
                "blurb": "blah"
            }
        }, STATUS_REPORTING, None, "http://link"),
        ({
            "meeting_id": "town_council_1234_2026",
            "doc_type": "minutes",
            "byline": "gpt-4o-mini",
            "meeting_date": "2026-01-05",
            "summary": {
                "meeting_date": "2026-01-05",
                "headline": "headline",
                "bullets": ["bullet", "bullet"],
                "blurb": "blah"
            }
        }, STATUS_REPORTING, None, "http://link")]
    
    meeting_id_1 = "town_council_1265_2026"
    meeting_id_2 = "town_council_1234_2026"

    seed_test_db(db_conn, articles=articles)

    # first call raises value error
    with pytest.raises(ValueError):
        _get_document_statuses(meeting_id_1)

    # second call succeeds
    assert _get_document_statuses(meeting_id_2) == [STATUS_REPORTING, STATUS_REPORTING]

def test_v11_allow_list_less_than_required(editor_db_allow_list, mock_anthropic_client, monkeypatch):
    """Allow list with minutes only returns partial assignment status. db backed"""

    documents = [
        {"doc_type": "agenda", "text": "blah", "doc_url": "http://link"},
        {"doc_type": "minutes", "text": "blah", "doc_url": "http://link"}
        ]
    monkeypatch.setattr("wuiw.editor.ALLOW_DOCS_WRITER", ["minutes"])
    monkeypatch.setattr("wuiw.writer.ALLOW_DOCS_WRITER", ["minutes"])
    assignment = {"meeting_id": "town_council_5643_2026", "meeting_type": "regular_meeting", "materials": "https://link/to/materials/page"}

    with patch("wuiw.editor.fetch_documents") as mock_fetch, \
         patch("wuiw.editor.record_document_count") as mock_count, \
         patch.dict(os.environ, {"PROVIDER": "Anthropic"}):
        mock_fetch.return_value = (documents, STATUS_ASSIGNED, "docs fetched", 3)

        cur = editor_db_allow_list.cursor()
        cur.execute(
            """SELECT status FROM assignments WHERE meeting_id = %s""", (assignment["meeting_id"],)
        )
        assert cur.fetchone()[0] == STATUS_ASSIGNED

        cur.execute(
            """SELECT status FROM articles WHERE meeting_id = %s and doc_type = 'minutes'""", (assignment["meeting_id"],)
        )
        assert cur.fetchone()[0] == STATUS_REPORTING

        result = handle_assignment(assignment)

        # now assignment should be partial, minutes done, voting grid done, and agenda pending
        cur.execute(
            """SELECT status FROM assignments WHERE meeting_id = %s""", (assignment["meeting_id"],)
        )
        assert cur.fetchone()[0] == STATUS_PARTIAL

        cur.execute(
            """SELECT status FROM articles WHERE meeting_id = %s and doc_type = 'minutes'""", (assignment["meeting_id"],)
        )
        assert cur.fetchone()[0] == STATUS_DONE

        cur.execute(
            """SELECT status FROM articles WHERE meeting_id = %s and doc_type = 'agenda'""", (assignment["meeting_id"],)
        )
        assert cur.fetchone()[0] == STATUS_REPORTING
        
        cur.close()

def test_v11_fetch_documents_writes_voting_grid(editor_db_allow_list, monkeypatch, mock_request, no_sleep_till_brooklyn):
    """Allow list with minutes only returns partial assignment status. db backed"""
    monkeypatch.setattr("wuiw.editor.ALLOW_DOCS_WRITER", ["agenda", "minutes", "voting_grid"])
    monkeypatch.setattr("wuiw.writer.ALLOW_DOCS_WRITER", ["agenda", "minutes", "voting_grid"])
    assignment = {"meeting_id": "town_council_5643_2026", "meeting_type": "regular_meeting", "materials": "https://link/to/materials/page"}
    documents = [{"doc_type": "voting_grid", "text": None, "status": STATUS_DONE, "error": None, "doc_url": "http://link"}]

    result = handle_assignment(assignment)

    cur = editor_db_allow_list.cursor()
    cur.execute(
        """SELECT status FROM articles WHERE meeting_id = %s AND doc_type = 'voting_grid'""", (assignment["meeting_id"],)
    )
    assert cur.fetchone()[0] == STATUS_DONE

    cur.close()