from __future__ import annotations

import logging
import os
import sys

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

def setup_logger() -> logging.Logger:
    env_level = os.getenv("LOG_LEVEL", "INFO").upper()
    log_level = getattr(logging, env_level, logging.INFO)

    logging.basicConfig(
        level=log_level,
        format=LOG_FORMAT,
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True
    )

    noisy_libs = ["httpcore", "httpx", "websockets", "asyncio", "sqlalchemy", "urllib3"]
    for lib in noisy_libs:
        logging.getLogger(lib).setLevel(logging.WARNING)

    debug_soap = os.getenv("DEBUG_SOAP", "false").lower() == "true"
    if debug_soap:
        logging.getLogger("zeep.transports").setLevel(logging.DEBUG)
        logging.getLogger("zeep").setLevel(logging.DEBUG)
    else:
        logging.getLogger("zeep.transports").setLevel(logging.WARNING)
        logging.getLogger("zeep").setLevel(logging.WARNING)

    return logging.getLogger("agro_inventory")

logger = setup_logger()
