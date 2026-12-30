
from getpass import getpass
from werkzeug.security import generate_password_hash
from database import get_db_connection


def create_admin():

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            # Check whether a user account already exists
            cursor.execute("SELECT COUNT(*) FROM users")
            user_count = cursor.fetchone()[0]

            if user_count > 0:
                print("A user account already exists.")
                print("Administrator setup is only allowed once.")
                return

            print("\n===== BEANTRACK ADMINISTRATOR SETUP =====\n")

            full_name = input("Enter full name: ").strip()
            username = input("Enter username: ").strip()

            if not full_name or not username:
                print("Full name and username are required.")
                return

            password = getpass("Enter password: ")
            confirm_password = getpass("Confirm password: ")

            if len(password) < 8:
                print("Password must contain at least 8 characters.")
                return

            if password != confirm_password:
                print("Passwords do not match.")
                return

            # Securely hash the password
            password_hash = generate_password_hash(password)

            # Insert the first Administrator account
            cursor.execute("""
                INSERT INTO users
                    (full_name, username, password_hash, role)
                VALUES
                    (%s, %s, %s, %s)
            """, (
                full_name,
                username,
                password_hash,
                "Administrator"
            ))

        connection.commit()

        print("\nAdministrator account created successfully!")
        print("You can now use these credentials to log in.")

    except Exception as error:

        if connection:
            connection.rollback()

        print("\nAn error occurred while creating the account.")
        print("Error:", error)

    finally:

        if connection:
            connection.close()


if __name__ == "__main__":
    create_admin()
