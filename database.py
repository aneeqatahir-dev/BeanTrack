
import psycopg
from config import Config


def get_db_connection():
    try:
        connection = psycopg.connect(
            host=Config.DB_HOST,
            port=Config.DB_PORT,
            dbname=Config.DB_NAME,
            user=Config.DB_USER,
            password=Config.DB_PASSWORD
        )

        return connection

    except psycopg.Error as error:
        print("Database connection error:", error)
        raise
