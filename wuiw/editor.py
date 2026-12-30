import psycopg2
import psycopg2.extras
import json
import logging
import smtplib
import os
from email.mime.text import MIMEText
from wuiw.config import get_db_connection
from wuiw.config import REQUIRED_DOCS, STATUS_ASSIGNED, STATUS_REPORTING, STATUS_PARTIAL, STATUS_COMPLETE, SUPPORTED_DOCS, ALLOW_DOCS_WRITER, STATUS_PENDING, STATUS_FAILED, STATUS_ZERO, STATUS_DONE, STATUS_DEAD_LEAD
from wuiw.reporter import fetch_documents
from wuiw.writer import process_assignment

logger = logging.getLogger(__name__)

def update_status(meeting_id, status, error_message=None):
    """Update status of an assignment in the database
    
    Args:
        meeting_id (str): composite meeting id
        status (str): assignment status as prescribed in config
        error_message (str): message with info about errors that occured in this assignment upstream
    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        if error_message:
            cur.execute("UPDATE assignments SET status = %s, error_message = %s where meeting_id=%s", (status, error_message, meeting_id))
        else:
            cur.execute("UPDATE assignments SET status = %s, error_message = NULL WHERE meeting_id = %s", (status, meeting_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise
    finally:
       if cur: cur.close()
       if conn: conn.close()

def save_assignments(rss_assignments, run_id=None):
    """Add new assignments from intake.get_rss() to the assignments table
    
    Args:
        rss_assignments (lis): List of assignments produced by either intake.get_rss() or intake.backfill()
        run_id (int): global run id associated with the cron run
    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        for assignment in rss_assignments:
            cur.execute(
                """INSERT INTO assignments (meeting_id, meeting_type, body, published_date, materials, last_run_id)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (meeting_id) DO UPDATE SET
                    meeting_type=EXCLUDED.meeting_type,
                    materials=EXCLUDED.materials,
                    body=EXCLUDED.body,
                    published_date=EXCLUDED.published_date,
                    status='pending',
                    last_run_id=EXCLUDED.last_run_id
                WHERE assignments.materials != EXCLUDED.materials
                """, (assignment['meeting_id'], assignment['meeting_type'], assignment['body'], assignment['published_date'], assignment['materials'], run_id)
                )
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

def assign():
    """Review db for assignments with status=STATUS_PENDING and return them
    
    Returns:
        assignments (lis): list of pending assignments to be sent to reporter
    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            """SELECT meeting_id, meeting_type, materials, status
            FROM assignments
            WHERE status = 'pending'
            """
        )
        assignments = cur.fetchall()
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

    for assignment in assignments:
        update_status(assignment['meeting_id'], STATUS_ASSIGNED)

        # Populate articles table
        conn = None
        cur = None
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            for doc_type in SUPPORTED_DOCS:
                cur.execute(
                    """
                    INSERT INTO articles (meeting_id, doc_type, status)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (meeting_id, doc_type) DO NOTHING
                    """,
                    (assignment['meeting_id'], doc_type, STATUS_REPORTING))
            conn.commit()
    
        except Exception as e:
            conn.rollback()
            raise
        finally:
            if cur: cur.close()
            if conn: conn.close()

    # TODO Gather assignments with STATUS_PARTIAL, too

    return assignments

def retry():
    """Scoop up assignments with STATUS_PARTIAL and retry them"""
    pass

def save_articles(articles):
    """Recieve articles from writer.write_article() and add them to the articles table
    
    Args:
        articles (lis): list of dicts containing article data ("headline", "summary", etc...)
    """
    if articles:
        logger.info("Saving articles...")
        #TODO put a check here to make sure articles is a list of tuples, not dicts
        conn = None
        cur = None
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            for article in articles:
                try:
                    cur.execute(
                        """
                        UPDATE articles SET
                            status = %s,
                            meeting_date = %s,
                            byline = %s,
                            summary = %s,
                            doc_url = %s
                        WHERE meeting_id = %s AND doc_type = %s
                        """,
                        (article[1], article[0]['meeting_date'], article[0]['byline'], json.dumps(article[0]['summary']), article[3], article[0]["meeting_id"], article[0]["doc_type"])
                    )
                except KeyError: # writer returns a blank article
                    cur.execute(
                        """
                        UPDATE articles SET
                            status = %s,
                            doc_url = %s
                        WHERE meeting_id = %s AND doc_type = %s
                        """,
                        (article[1], article[3], article[0]["meeting_id"], article[0]["doc_type"])
                    )
                print(f"Article saved: {article[0]['meeting_id']} {article[0]['doc_type']} {article[3]}")
                logger.info(f"Article saved: {article[0]['meeting_id']} {article[0]['doc_type']}")

            conn.commit()
        except Exception as e:
            conn.rollback()
            raise
        finally:
            if cur: cur.close()
            if conn: conn.close()
    else:
        logger.warning("No articles to save.")
    


def open_intake(start):
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""INSERT INTO intake_records (run_started_at)
                    VALUES (%s)
                    RETURNING id;""", (start,))
        run_id = cur.fetchone()[0]
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()
    
    return run_id

def close_intake(run_id, stop, status, new_assignments, failed_assignments, error=None):
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""UPDATE intake_records
                    SET run_completed_at = %s,
                        status = %s,
                        new_assignments = %s,
                        failed_assignments = %s,
                        error_message = %s
                    WHERE id = %s;""",
                    (stop, status, new_assignments, failed_assignments, error, run_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

def save_civic_log(logs):
    """save outgoing request logs to town servers

    Args:
        logs (lis): list of tuples returned by civic_log.info
    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        for log in logs:
            try:
                cur.execute("""
                            INSERT INTO civic_requests (run_id, timestamp, url, response_status)
                            VALUES (%s, %s, %s, %s)""",
                            (log[0], log[1], log[2], log[3]))
                conn.commit()
            except Exception as e:
                conn.rollback()
                logger.warning(f"{e}")
                continue
    finally:    
        if cur: cur.close()
        if conn: conn.close()

def save_ai_log(logs):
    """save outgoing request logs to ai providers

    Args:
        logs (lis): list of tuples returned by ai_log.info
    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        for log in logs:
            try:
                cur.execute("""
                            INSERT INTO ai_requests (run_id, timestamp, provider, status, input_tokens, output_tokens)
                            VALUES (%s, %s, %s, %s, %s, %s)""",
                            (log[0], log[1], log[2], log[3], log[4], log[5]))
                conn.commit()
            except Exception as e:
                conn.rollback()
                logger.warning(f"{e}")
                continue
    finally:
        if cur: cur.close()
        if conn: conn.close()

def send_alert(error):
    """Email the developer when the wuiw.main routine fails

    Args:
        error (str): error message
    """
    sender = os.getenv("ALERT_EMAIL")
    password = os.getenv("ALERT_EMAIL_PASSWORD")
    recipient = os.getenv("ALERT_EMAIL")  # send to yourself

    msg = MIMEText(f"WUIW pipeline failed.\n\nError: {error}")
    msg["Subject"] = "WUIW Pipeline Failure"
    msg["From"] = sender
    msg["To"] = recipient

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender, password)
            server.sendmail(sender, recipient, msg.as_string())
        logger.info("Failure alert sent")
    except Exception as e:
        logger.error("Failed to send alert: %s", e)

def update_article(meeting_id, updates, resolved=False):
    """saves edits, sets reviewed = True, optionally resolves all open error reports
    updates is type dict and is constructed by the POST route when updates are submitted

    Args:
        meeting_id (str): composite meeting id (example: town_council_1234_2025)
        updates (dict): constructed by the form in the POST '/admin/articles/<meeting_id>' route
            {
            "assignment": {
                "meeting_type": "Regular Meeting"
            },
            "article": {
                "agenda": {
                    "items": ["items"]
                },
                "minutes": {
                    "meeting_date": "2025-03-01",
                    "headline": "headline",
                    "bullets": ["bullets"],
                    "blurb": "blurb"
                    }
                }
            }
        resolved (bool, optional): Toggles resolved status. Defaults to False.

    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        # update assignments.meeting_type
        cur.execute("""UPDATE assignments SET meeting_type = %s WHERE meeting_id = %s""",
                    (updates["assignment"]["meeting_type"], meeting_id))

        # update articles.meeting_date and articles.summary
        for doc_type, data in updates["article"].items():
            if doc_type == "agenda":
                pass

            if doc_type == "minutes":
                cur.execute("""UPDATE articles SET
                            summary = %s,
                            meeting_date = %s
                            WHERE meeting_id = %s AND doc_type = %s""",
                            (json.dumps(data), data["meeting_date"], meeting_id, doc_type))

            if doc_type == "voting_grid":
                pass

        # update assignments.reviewed
        cur.execute("""UPDATE assignments SET reviewed = TRUE
                    WHERE meeting_id = %s""",
                    (meeting_id,))

        # update error_reports.status
        if resolved:
            cur.execute("""UPDATE error_reports SET resolved = TRUE
                        WHERE meeting_id = %s""",
                        (meeting_id,))

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.warning(f"{e}")
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()
    

def report_error(meeting_id, error_text):
    """inserts a new row to error_reports
    
    Args:
        meeting_id (str): composit meeting id
        error_text (str): error message from the POST '/report-error' route
    """
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""INSERT INTO error_reports (meeting_id, report_text) VALUES (%s, %s)""",
                    (meeting_id, error_text))
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.warning(f"{e}")
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()
    

def publish_article(meeting_id, published=True):
    """toggles published boolean on an assignment"""
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""UPDATE assignments SET published = %s
                    WHERE meeting_id = %s""",
                    (published, meeting_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.warning(f"{e}")
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

def approve_article(meeting_id, reviewed=True):
    """toggles reviewed boolean on an assignment"""
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""UPDATE assignments SET reviewed = %s
                    WHERE meeting_id = %s""",
                    (reviewed, meeting_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.warning(f"{e}")
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

def record_document_count(meeting_id, available, summarized):
    #TODO make sure assignment['available_documents'] is in assignment and add it to the query
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        if summarized >= 0 and summarized < available:
            status = STATUS_PARTIAL
        elif summarized == available and available == 0:
            status = STATUS_PARTIAL
        elif summarized == available:
            status = STATUS_COMPLETE

        cur.execute(
            """UPDATE assignments SET documents_available = %s, documents_summarized = %s, status = %s WHERE meeting_id = %s""",
            (available, summarized, status, meeting_id)
        )
        
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.warning(f"{e}")
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

def _get_document_statuses(meeting_id):
    """Return a list of all required document statuses for a given assignment"""
    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            "SELECT doc_type, status FROM articles "
            "WHERE meeting_id = %s AND doc_type = ANY(%s)",
            (meeting_id, list(REQUIRED_DOCS)),
        )
        found = {r["doc_type"]: r["status"] for r in cur.fetchall()}
        missing = set(REQUIRED_DOCS) - found.keys()
        if missing:
            raise ValueError(f"{meeting_id}: no article row for {sorted(missing)}")                
    except Exception as e:
        conn.rollback()
        raise
    finally:
        if cur: cur.close()
        if conn: conn.close()

    return [found[t] for t in REQUIRED_DOCS]

DEAD = {STATUS_DEAD_LEAD, STATUS_ZERO}
def _assignment_status(statuses):          # agenda + minutes only
    n = len(statuses)
    done = sum(s == STATUS_DONE for s in statuses)
    dead = sum(s in DEAD for s in statuses)
    if done == n: return STATUS_COMPLETE
    if dead == n: return STATUS_FAILED
    if done == 0 and dead == 0: return STATUS_PENDING
    return STATUS_PARTIAL

def handle_assignment(assignment):
    """Process one assignment. Returns the final assignment status."""
    meeting_id = assignment["meeting_id"]
    try:
        documents, status, error, available_docs = fetch_documents(assignment["materials"])
        if not documents:
            update_status(meeting_id, STATUS_PENDING, error)
            return STATUS_PENDING

        allowed = [d for d in documents if d["doc_type"] in ALLOW_DOCS_WRITER]
        deferred = [d for d in documents if d["doc_type"] not in ALLOW_DOCS_WRITER] # TODO, need logic to capture when voting_grid is deferred, because that won't block status complete

        if not allowed:
            update_status(meeting_id, STATUS_PENDING, "waiting for writer-allowed documents")
            return STATUS_PENDING

        articles = process_assignment(assignment, documents)
        if not articles:
            update_status(meeting_id, STATUS_FAILED, "all writes failed")
            return STATUS_FAILED

        save_articles(articles)
        record_document_count(meeting_id, available_docs, len(articles))

        # Assignment status logic tree here
        
        document_statuses = _get_document_statuses(meeting_id)
        final, note = _assignment_status(document_statuses), None

        # done = sum(s == STATUS_DONE for s in statuses)
        # dead = sum(s in DEAD for s in statuses)
        # if done == len(REQUIRED_DOCS): # both minutes and agenda are done
        #     final, note =  STATUS_COMPLETE, "agenda and minutes summarized"
        # elif done == len(ALLOW_DOCS_WRITER) and set(ALLOW_DOCS_WRITER).issubset(REQUIRED_DOCS): # allowed docs written but allowed is a subset of required
        #     final, note = STATUS_COMPLETE, f"allowed document types {ALLOW_DOCS_WRITER} summarized"
        # elif done and deferred:
        #     final, note =  STATUS_PARTIAL, f"deferred doc types={sorted({d['doc_type'] for d in deferred})}"
        # elif done:
        #     final, note = STATUS_PARTIAL, f"{len(allowed) - len(articles)} allowed write(s) failed"
        # elif dead == len(REQUIRED_DOCS):
        #     final, note = STATUS_FAILED, "all writes failed"
        # else:
        #     final, note = STATUS_PENDING, "see logs"
        
        update_status(meeting_id, final, note)
        return final


    except Exception as e:
        logger.exception("assignment=%s crashed", meeting_id)
        update_status(meeting_id, STATUS_FAILED, f"unhandled: {type(e).__name__}: {e}")
        return STATUS_FAILED