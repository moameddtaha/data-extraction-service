from flask import Flask
from flask_cors import CORS
import logging
import os

from config import get_config
from api.routes import create_api
from loki_logger import configure_app_logging
from models.database import initialize_database

def create_app(config_name: str = None) -> Flask:
    """Application factory function"""
    
    # Create Flask app
    app = Flask(__name__)
    
    # Load configuration
    config = get_config(config_name)
    app.config.from_object(config)
    
    # Setup CORS
    CORS(app, resources={
        r"/api/*": {
            "origins": ["http://localhost:3000", "http://localhost:8080", "http://localhost:3001"],
            "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            "allow_headers": ["Content-Type", "Authorization"]
        },
        r"/docs/*": {
            "origins": ["http://localhost:3000", "http://localhost:8080", "http://localhost:3001"],
            "methods": ["GET"],
            "allow_headers": ["Content-Type"]
        }
    })
    
    # Setup logging
    setup_logging(app, config)
    # Initialize database tables
    initialize_database()
    
    api = create_api()
    # Initialize Flask-RESTX API
    api.init_app(app)
    
    # Top-level health check (same payload as /api/health), used by Docker and the test script
    @app.route('/health', endpoint='service_health')
    def service_health():
        from datetime import datetime, timezone
        from models.database import check_database_health

        db_status = check_database_health()
        db_ok = bool(db_status.get("healthy")) if isinstance(db_status, dict) else bool(db_status)
        body = {
            "status": "healthy" if db_ok else "unhealthy",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": config.DLT_PIPELINE_NAME,
            "source_type": "hubspot_deals",
            "database": "connected" if db_ok else "unavailable",
            "version": config.APP_VERSION,
        }
        return body, (200 if db_ok else 503)

    # Root route
    @app.route('/')
    def index():
        prefix = config.API_PREFIX
        return {
            "service": config.APP_TITLE,
            "version": config.APP_VERSION,
            "documentation": config.API_DOCS_PATH,
            "health": "/health",
            "endpoints": {
                "start_scan": f"POST {prefix}/scan/start",
                "scan_status": f"GET {prefix}/scan/{{scan_id}}/status",
                "pause_scan": f"POST {prefix}/scan/{{scan_id}}/pause",
                "resume_scan": f"POST {prefix}/scan/{{scan_id}}/resume",
                "cancel_scan": f"POST {prefix}/scan/{{scan_id}}/cancel",
                "list_scans": f"GET {prefix}/scan/list",
                "result_tables": f"GET {prefix}/results/{{scan_id}}/tables",
                "results": f"GET {prefix}/results/{{scan_id}}/result?tableName=hubspot_deals",
                "pipeline_info": f"GET {prefix}/pipeline/info",
                "cleanup": f"POST {prefix}/maintenance/cleanup"
            }
        }

    return app


def setup_logging(app: Flask, config):
    """Setup application logging"""
    
    # Configure basic logging
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL),
        format=config.LOG_FORMAT
    )
    
    # Setup Loki logging if enabled - ONLY ONCE
    if config.LOKI_ENABLED and not hasattr(app, '_loki_configured'):
        try:
            configure_app_logging(app)
            app._loki_configured = True  # Mark as configured
            app.logger.info("Loki logging enabled")
        except Exception as e:
            app.logger.warning(f"Failed to setup Loki logging: {e}")


# Create app instance
app = create_app()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    host = os.environ.get('HOST', '0.0.0.0')
    debug = os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'
    
    app.run(host=host, port=port, debug=debug)
