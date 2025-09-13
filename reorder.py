import logging
import time
import sys
import os
from logging.handlers import TimedRotatingFileHandler
from transmission_rpc import Client
from transmission_rpc.error import TransmissionError, TransmissionConnectError, TransmissionAuthError
from datetime import datetime, timedelta
from dotenv import load_dotenv

# --- 1. CONFIGURATION ---
load_dotenv()  # Load .env file

HOST = os.getenv("HOST", "192.168.68.100")
PORT = int(os.getenv("PORT", 9091))
USERNAME = os.getenv("USERNAME", "casaos")
PASSWORD = os.getenv("PASSWORD", "casaos")
DOWNLOAD_LIMIT_GLOBAL = int(os.getenv("DOWNLOAD_LIMIT_GLOBAL", 20))
METADATA_RETRIEVAL_LIMIT = int(os.getenv("METADATA_RETRIEVAL_LIMIT", 5))
LOG_FILE_PATH = os.getenv("LOG_FILE_PATH", "/scripts/arr/reorder.log")

PRIORITY_WEIGHTS = {
    'download_speed': float(os.getenv("WEIGHT_DOWNLOAD_SPEED", 1.0)),
    'completion': float(os.getenv("WEIGHT_COMPLETION", 1.0)),
    'num_peers': float(os.getenv("WEIGHT_NUM_PEERS", 0.5)),
    'num_trackers': float(os.getenv("WEIGHT_NUM_TRACKERS", 0.25)),
    'num_seeds': float(os.getenv("WEIGHT_NUM_SEEDS", 3.0)),
    'eta_seconds': float(os.getenv("WEIGHT_ETA_SECONDS", 2.5)),
    'activity_timestamp': float(os.getenv("WEIGHT_ACTIVITY_TIMESTAMP", 1.5)),
}

# --- 1b. SEEDING CONFIGURATION ---
SEED_RATIO_LIMIT = float(os.getenv("SEED_RATIO_LIMIT", 0.001))
SEED_RATIO_LIMITED = os.getenv("SEED_RATIO_LIMITED", "True").lower() in ["true", "1", "yes"]
SEED_QUEUE_ENABLED = os.getenv("SEED_QUEUE_ENABLED", "False").lower() in ["true", "1", "yes"]
IDLE_SEEDING_LIMIT = int(os.getenv("IDLE_SEEDING_LIMIT", 0))
IDLE_SEEDING_LIMIT_ENABLED = os.getenv("IDLE_SEEDING_LIMIT_ENABLED", "True").lower() in ["true", "1", "yes"]


# --- 2. LOGGING SETUP ---
logger = logging.getLogger('transmission-prioritizer')
logger.setLevel(logging.INFO)
log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(log_formatter)
logger.addHandler(stream_handler)

try:
    file_handler = TimedRotatingFileHandler(
        LOG_FILE_PATH, when='midnight', interval=1, backupCount=7
    )
    file_handler.setFormatter(log_formatter)
    logger.addHandler(file_handler)
    logger.info(f"File logging enabled to: {LOG_FILE_PATH}")
except PermissionError:
    logger.warning(f"Permission denied to write to '{LOG_FILE_PATH}'. File logging is disabled.")
except Exception as e:
    logger.warning(f"An unexpected error occurred while setting up file logging: {e}. File logging is disabled.")


# --- 3. HELPER FUNCTIONS ---
def log_transmission_error(action, error):
    """Helper function to log Transmission errors consistently."""
    logger.error(f"Error {action}: {error}")

def normalize(value, max_value):
    """Normalizes a value to a 0-100 scale, handling division by zero."""
    return min(100, (value / max_value) * 100) if max_value else 0

def normalize_inverse(value, max_value_for_norm):
    """Inverse normalization for values like ETA, where a lower value is better."""
    if value == float('inf') or max_value_for_norm == 0:
        return 0
    normalized = ((max_value_for_norm - value) / max_value_for_norm) * 100
    return min(100, max(0, normalized))

def get_max_values(torrents):
    """Calculates the maximum values for normalization from all torrents."""
    max_values = {key: 0 for key in PRIORITY_WEIGHTS}
    for torrent in torrents:
        max_values['download_speed'] = max(max_values['download_speed'], torrent.rate_download or 0)
        max_values['completion'] = max(max_values['completion'], torrent.percent_done or 0)
        max_values['num_peers'] = max(max_values['num_peers'], len(torrent.peers or []))
        max_values['num_trackers'] = max(max_values['num_trackers'], len(torrent.trackers or []))
        max_values['num_seeds'] = max(max_values['num_seeds'], sum(tracker.seeder_count for tracker in (torrent.tracker_stats or [])))

        current_eta_seconds = torrent.eta.total_seconds() if torrent.eta is not None and torrent.eta.total_seconds() >= 0 else float('inf')
        if current_eta_seconds != float('inf'):
            max_values['eta_seconds'] = max(max_values['eta_seconds'], current_eta_seconds)

        current_activity_timestamp = torrent.activity_date.timestamp() if torrent.activity_date is not None else 0
        max_values['activity_timestamp'] = max(max_values['activity_timestamp'], current_activity_timestamp)

    for key in max_values:
        max_values[key] = max(1, max_values[key])

    return max_values

def calculate_priority_score(torrent, max_values):
    """Calculates the priority score for a single torrent based on weighted, normalized metrics."""
    try:
        metrics = {
            'download_speed': torrent.rate_download or 0,
            'completion': torrent.percent_done or 0,
            'num_peers': len(torrent.peers or []),
            'num_trackers': len(torrent.trackers or []),
            'num_seeds': sum(tracker.seeder_count for tracker in (torrent.tracker_stats or [])),
            'eta_seconds': torrent.eta.total_seconds() if torrent.eta is not None and torrent.eta.total_seconds() >= 0 else float('inf'),
            'activity_timestamp': torrent.activity_date.timestamp() if torrent.activity_date is not None else 0
        }

        score = 0
        for key, weight in PRIORITY_WEIGHTS.items():
            if key == 'eta_seconds':
                score += weight * normalize_inverse(metrics[key], max_values[key])
            else:
                score += weight * normalize(metrics[key], max_values[key])

        logger.info(f"Score for '{torrent.name}': {score:.2f} (Speed: {metrics['download_speed']}, Comp: {metrics['completion']:.2f}, Peers: {metrics['num_peers']}, ETA: {metrics['eta_seconds']:.2f})")
        return score

    except Exception as e:
        log_transmission_error(f"calculating priority score for {torrent.name}", e)
        return float('-inf')

# --- 4. CORE LOGIC FUNCTIONS ---
def set_queue_positions(client, torrents):
    """Sets the queue position for all torrents based on their priority score."""
    max_values = get_max_values(torrents)
    torrents.sort(key=lambda t: calculate_priority_score(t, max_values), reverse=True)

    incomplete_torrents = []
    completed_torrents = []

    for torrent in torrents:
        if torrent.percent_done >= 1.0:
            completed_torrents.append(torrent)
        else:
            incomplete_torrents.append(torrent)

    reordered_torrents = incomplete_torrents + completed_torrents

    for position, torrent in enumerate(reordered_torrents):
        try:
            client.change_torrent(torrent.id, queue_position=position)
            logger.debug(f"Set queue position {position} for torrent '{torrent.name}'.")
        except TransmissionError as e:
            log_transmission_error(f"changing queue position for {torrent.name}", e)

def manage_torrent_states(client, torrents):
    """Starts downloads up to global limit and stops completed torrents to prevent seeding."""
    num_started_torrents = 0
    num_metadata_retrieving = 0

    for torrent in torrents:

        # Stop fully completed torrents to prevent seeding
        if torrent.percent_done >= 1.0:
            if torrent.status not in ['stopped', 'paused']:
                try:
                    client.stop_torrent(torrent.id)
                    logger.info(f"Stopped completed torrent '{torrent.name}' to prevent seeding.")
                except TransmissionError as e:
                    log_transmission_error(f"stopping torrent {torrent.name}", e)
            continue  # skip counting toward download limit

        # Limit total downloads to DOWNLOAD_LIMIT_GLOBAL
        if num_started_torrents >= DOWNLOAD_LIMIT_GLOBAL:
            if torrent.status not in ['stopped', 'paused']:
                try:
                    client.stop_torrent(torrent.id)
                    logger.info(f"Paused torrent '{torrent.name}' due to global download limit.")
                except TransmissionError as e:
                    log_transmission_error(f"stopping torrent {torrent.name}", e)
            continue

        # Handle metadata retrieval first
        if torrent.metadata_percent_complete < 1:
            if num_metadata_retrieving < METADATA_RETRIEVAL_LIMIT:
                if torrent.status not in ['downloading', 'download pending']:
                    try:
                        client.start_torrent(torrent.id)
                        logger.info(f"Started torrent '{torrent.name}' for metadata retrieval.")
                    except TransmissionError as e:
                        log_transmission_error(f"starting metadata torrent {torrent.name}", e)
                num_metadata_retrieving += 1
                num_started_torrents += 1
                continue  # skip to next torrent
            else:
                if torrent.status not in ['stopped', 'paused']:
                    try:
                        client.stop_torrent(torrent.id)
                        logger.info(f"Paused torrent '{torrent.name}' to respect metadata limit.")
                    except TransmissionError as e:
                        log_transmission_error(f"stopping torrent {torrent.name}", e)
                continue

        # Start normal download if below global limit
        if torrent.status not in ['downloading', 'download pending']:
            try:
                client.start_torrent(torrent.id)
                logger.info(f"Started torrent '{torrent.name}' for downloading.")
            except TransmissionError as e:
                log_transmission_error(f"starting torrent {torrent.name}", e)
        num_started_torrents += 1

    logger.info(f"Total started torrents: {num_started_torrents}")


def set_session_limits(client):
    """Ensures the Transmission session has the correct queue settings."""
    try:
        session = client.get_session()
        if not session.download_queue_enabled or session.download_queue_size != DOWNLOAD_LIMIT_GLOBAL:
            client.set_session(download_queue_enabled=True, download_queue_size=DOWNLOAD_LIMIT_GLOBAL)
            logger.info(f"Download queue enabled and size set to {DOWNLOAD_LIMIT_GLOBAL}.")
        else:
            logger.info("Download queue is already enabled with the correct size.")

        # Set seeding limits
        if (session.seed_ratio_limit != SEED_RATIO_LIMIT
            or session.seed_ratio_limited != SEED_RATIO_LIMITED
            or session.seed_queue_enabled != SEED_QUEUE_ENABLED
            or session.idle_seeding_limit != IDLE_SEEDING_LIMIT
            or session.idle_seeding_limit_enabled != IDLE_SEEDING_LIMIT_ENABLED):
                client.set_session(
                        seed_ratio_limit=SEED_RATIO_LIMIT,
                        seed_ratio_limited=SEED_RATIO_LIMITED,
                        seed_queue_enabled=SEED_QUEUE_ENABLED,
                        idle_seeding_limit=IDLE_SEEDING_LIMIT,
                        idle_seeding_limit_enabled=IDLE_SEEDING_LIMIT_ENABLED
                    )
                logger.info(
                    f"Updated session limits: "
                    f"seed_ratio_limit={SEED_RATIO_LIMIT}, "
                    f"seed_ratio_limited={SEED_RATIO_LIMITED}, "
                    f"seed_queue_enabled={SEED_QUEUE_ENABLED}, "
                    f"idle_seeding_limit={IDLE_SEEDING_LIMIT}, "
                    f"idle_seeding_limit_enabled={IDLE_SEEDING_LIMIT_ENABLED}"
                )
        else:
            logger.info("Seed ratio limit and seed queue size parameters are correctly set.")
    except TransmissionError as e:
        log_transmission_error("setting session limits", e)

def run_priority_adjustment():
    """Main function to run the dynamic priority adjustment once."""
    try:
        client = Client(host=HOST, port=PORT, username=USERNAME, password=PASSWORD)
    except (TransmissionConnectError, TransmissionAuthError) as e:
        log_transmission_error("connecting to Transmission client", e)
        return

    logger.info("--- Starting one-time priority adjustment ---")

    set_session_limits(client)

    torrents = client.get_torrents()

    set_queue_positions(client, torrents)

    manage_torrent_states(client, torrents)

    logger.info("--- One-time adjustment complete. ---")

if __name__ == '__main__':
    run_priority_adjustment()
