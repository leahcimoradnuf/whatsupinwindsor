# Module for writing content using AI Authors
import logging
from datetime import datetime
from wuiw.config import get_provider, STATUS_DRAFT, STATUS_DONE, SUPPORTED_DOCS, ALLOW_DOCS_WRITER
from wuiw.log import ai_log

logger = logging.getLogger(__name__)

REQUIRED_KEYS = ["meeting_date", "headline", "bullets", "blurb"]

def receive_assignment(text, doc_type):
    pass

def chunk_packet(text, doc_type):
    pass
    
def review_article(draft):
    """Run checks on data coming back from AI provider
   
    Args:
        draft (dict): article information created by writer.write_article()
    """
    # check returned object is dictionary
    if not isinstance(draft, dict):
        return None, STATUS_DRAFT, "draft is not a dict"
    
    # check all keys exist
    missing = REQUIRED_KEYS - draft.keys()
    if missing:
        return None, STATUS_DRAFT, f"missing keys: {missing}"
    
    # check date format validation
    try:
        datetime.fromisoformat(draft["meeting_date"])
    except ValueError:
        logger.warning("date value: %s is not ISO format", draft["meeting_date"])
        return None, STATUS_DRAFT, f"date: {draft['meeting_date']} not in format YYYY-MM-DD"
    
    # check bullets is a list etc
    if not isinstance(draft["bullets"], list):
        return None, STATUS_DRAFT, "bullets is not a list"
    
    return draft, STATUS_DONE, None

# Main routine of writer.py
def write_article(meeting_id, text, doc_type, meeting_type="default"):
    """Send document text to journalist for summarization.
    
    Args:
        meeting_id (str): composite meeting id
        text (str): document text
        doc_type (str): document type for prompt construction
    
    Returns:
        article (tup): (article dictionary item, status, error message)

    Status tree:
    - SUCCESS: completed successfully
    - RETRY: failed in retry-able manner (drives assignment status to STATUS_PARTIAL)
    - FAILED: unrecoverable failure (blank or corrupt document, removes document from "available" count)
    """
    # first check for voting grid before pinging API
    if doc_type == "voting_grid":
        return {
            "meeting_id": meeting_id,
            "meeting_date": None,
            "byline": None,
            "doc_type": doc_type,
            "summary": None
            }, STATUS_DONE, None
    
    try:
        provider = get_provider()
        draft, client_status, input_tokens, output_tokens = provider.summarize(text, doc_type, meeting_type=meeting_type)
        ai_log.record(datetime.now(), provider.model, client_status, input_tokens, output_tokens)
    except Exception as e:
        ai_log.record(datetime.now(), provider.model, "FAIL", None, None)
        return None, STATUS_DRAFT, f"summarize failed: {e}"
    
    article, status, error = review_article(draft)
    
    if status == STATUS_DRAFT:
        # return a blank article, not None
        return {"meeting_id": meeting_id, "doc_type": doc_type}, STATUS_DRAFT, error
    
    return {
        "meeting_id": meeting_id,
        "meeting_date": article.get("meeting_date"),
        "byline": provider.model,
        "doc_type": doc_type,
        "summary": article
    }, STATUS_DONE, None

def process_assignment(assignment, documents):
    logger.info("Processing %s documents for assignment=%s", len(documents), assignment['meeting_id'])
    articles = []
    for doc in documents:
        doc_type = doc["doc_type"]

        if doc_type not in ALLOW_DOCS_WRITER:
            logger.info("skipping doc_type=%s meeting=%s", doc_type, assignment["meeting_id"])
            continue

        text = doc["text"]

        article, status, error = write_article(assignment["meeting_id"], text, doc_type, meeting_type=assignment["meeting_type"])

        if status != STATUS_DONE:
            logger.warning("write article for doc_type=%s failed, error: %s", doc_type, error)
            continue

        articles.append((article, status, error, doc["doc_url"]))

    return articles
        
            

    