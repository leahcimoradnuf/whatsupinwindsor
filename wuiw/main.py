import logging
from datetime import datetime
from wuiw.intake import get_rss
from wuiw.config import RSS_URL, STATUS_COMPLETE, STATUS_WARNING, STATUS_FAILED, STATUS_PARTIAL, STATUS_DONE, STATUS_PENDING, ALLOW_DOCS_WRITER
from wuiw.editor import save_articles, save_assignments, update_status, assign, open_intake, close_intake, save_ai_log, save_civic_log, send_alert, record_document_count
from wuiw.reporter import fetch_documents
from wuiw.writer import write_article, process_assignment
from wuiw.log import ai_log, civic_log

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.StreamHandler()]  # stdout
)

logger = logging.getLogger(__name__)

def main():
    """
    Main Pipeline Source Code
    """
    # Initialize run conditions
    run_id = None
    new_assignments = 0
    failed_assignments = 0
    run_status = STATUS_FAILED
    error = None
    ai_log.reset()
    civic_log.reset()

    try:
        run_id = open_intake(datetime.now())
        ai_log.set_run_id(run_id)
        civic_log.set_run_id(run_id)
        logger.info("WUIW pipeline started")

        # Fetch RSS feed
        logger.info("Pinging RSS feed.")
        try:
            new_leads = get_rss(RSS_URL)
        except Exception as e:
            logger.error("Feed parsing failed: %s", e)
            status = STATUS_FAILED
            error = "Feed parsing failed, see logs for details"
            raise
        logger.info(f"RSS fetch returned {len(new_leads)} new leads")
        
        # Enter new assignments to db table: assignments
        save_assignments(new_leads, run_id=run_id)
        logger.info(f"Assignments saved")

        # Compile a list of pending assignments
        assignments = assign() 
        new_assignments = len(assignments)
        logger.info(f"{len(assignments)} assignments pending")

        # Send assignments to reporter to transcribe docs. 
        for assignment in assignments:
            logger.info("processing assignment=%s", assignment['meeting_id'])
            supported = [d for d in documents if d["doc_type"] in ALLOW_DOCS_WRITER]
            documents, status, error, available_docs = fetch_documents(assignment["materials"])
            if not documents:
                update_status(assignment["meeting_id"], STATUS_PENDING, error)
                logger.warning(f"fetch_documents failed for {assignment['meeting_id']}: {error}")
                failed_assignments += 1
                continue
            logger.info(f"Fetched {len(documents)} documents for {assignment['meeting_id']}") 

            # Summarize documents. 
            logger.info("Handing off assignment=%s to writer", assignment['meeting_id'])
            articles = process_assignment(assignment, documents)

            if len(articles) == 0:
                logger.warning("no supported document types found for assignment=%s, no articles written", assignment['meeting_id'])
                update_status(assignment["meeting_id"], STATUS_FAILED, "Supported docs unavailable")
                continue
            
            # persist articles to db
            logger.info("%s of %s documents are supported. Articles for supported documents were written", len(articles), len(documents))
            logger.info("saving articles...")
            save_articles(articles)
            logger.info("articles saved")

            # persist count vs. available status
            record_document_count(assignment["meeting_id"], available_docs, len(articles))

            # record the assignment status
            final = STATUS_COMPLETE if len(articles) == len(supported) else STATUS_PARTIAL
            assignment_note = f"{available_docs} documents fetched. {len(supported)} supported. {len(articles)} articles written."
            update_status(assignment["meeting_id"], final, assignment_note)
            logger.info("assignment %s processed.", assignment['meeting_id']) 
        
        if failed_assignments == new_assignments and new_assignments > 0:
            run_status = STATUS_FAILED
            error = "all assignments failed"
        elif failed_assignments > 0 and failed_assignments < new_assignments:
            run_status = STATUS_WARNING
            error = f"{failed_assignments} assignments failed"
        else:
            run_status = STATUS_COMPLETE
            error = None

        logger.info("WUIW pipeline complete")
    except Exception as e:
        run_status = STATUS_FAILED
        error = "WUIW pipeline failed, see logs for details"
        logger.exception("WUIW pipeline failed")
        logger.error("Error: %s", e)
    finally:
        # log http/api requests
        save_civic_log(civic_log.info)
        save_ai_log(ai_log.info)

        if not run_id:
            logger.warning("WUIW pipeline not captured in intake_records. It may not have succeeded. Check logs for details.")
        else:
            close_intake(run_id, datetime.now(), run_status, new_assignments, failed_assignments, error=error)
        
        if run_status == STATUS_FAILED:
            send_alert(error)
        

if __name__ == "__main__":
    main()
