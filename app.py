from flask import Flask, jsonify, send_from_directory, request
from pathlib import Path
import os
import sys
import argparse
import socket
import logging

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

def create_app() -> Flask:
    app = Flask(__name__)

    # Configure JSON responses
    app.config['JSONIFY_PRETTYPRINT_REGULAR'] = True
    app.config['JSON_SORT_KEYS'] = False

    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format='[%(asctime)s] %(levelname)s in %(module)s: %(message)s'
    )
    logger = logging.getLogger(__name__)
    logger.info("Starting app initialization")

    # Route: Serve smoke-test HTML at root
    @app.route('/')
    def serve_smoke_test():
        base_dir = Path(__file__).resolve().parent
        filename = 'test_index.html'
        file_path = base_dir / filename
        if not file_path.is_file():
            logger.error(f"Smoke test file not found: {file_path}")
            return "Smoke test file not found.", 404
        return send_from_directory(str(base_dir), filename)

    # Route: Health check endpoint
    @app.route('/api/health')
    def health_check():
        return jsonify({"status": "ok"})

    logger.info("App initialization complete")
    return app

def find_free_port() -> int:
    """Find a free port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('', 0))
        return s.getsockname()[1]

def parse_cli_args():
    parser = argparse.ArgumentParser(description="Run the Carpool backend Flask server.")
    parser.add_argument('--host', type=str, default='0.0.0.0', help='Host to listen on (default: 0.0.0.0)')
    parser.add_argument('--port', type=int, help='Port to listen on (default: env PREVIEW_SERVER_PORT, PORT or random free port)')
    args = parser.parse_args()
    return args

app = create_app()

if __name__ == "__main__":
    args = parse_cli_args()

    host = args.host

    # Determine port precedence: CLI arg > PREVIEW_SERVER_PORT > PORT > random free port
    port_env_vars = ['PREVIEW_SERVER_PORT', 'PORT']
    port = args.port
    if port is None:
        for env_var in port_env_vars:
            val = os.getenv(env_var)
            if val and val.isdigit():
                port = int(val)
                break
    if port is None:
        port = find_free_port()

    # Log startup info
    logging.getLogger(__name__).info(f"Starting server on {host}:{port}")

    # Run Flask app with debug=False to avoid multiprocessing semaphore leaks
    app.run(host=host, port=port, debug=False)