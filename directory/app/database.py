
import os
import psycopg2

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://haystack:haystack123@directory_db:5432/haystack_directory"
)


def get_connection():
    return psycopg2.connect(
        DATABASE_URL,
        connect_timeout=1,
        options="-c statement_timeout=1000"
    )


def init_db():
    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS photos (
                    photo_id VARCHAR(100) PRIMARY KEY,
                    store_locations JSONB NOT NULL,
                    filename VARCHAR(255),
                    content_type VARCHAR(100),
                    metadata JSONB DEFAULT '{}'::jsonb,
                    status VARCHAR(20) DEFAULT 'active',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
