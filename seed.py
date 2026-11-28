import os, bcrypt, psycopg
from dotenv import load_dotenv
load_dotenv()

PASSWORD = "Test@12345"   
USERS = [
    ("creator1", "Creator One",  True,  False),
    ("creator2", "Creator Two",  True,  False),
    ("approver1", "Approver One", False, True),
    ("lead1",    "Lead One",     True,  True),
]

with psycopg.connect(os.environ["DATABASE_URL"], prepare_threshold=None) as conn:
    for username, name, is_c, is_a in USERS:
        h = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt()).decode()
        conn.execute(
            "INSERT INTO users (username, full_name, password_hash, is_creator, is_approver) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (username) DO NOTHING",
            (username, name, h, is_c, is_a))
    print("seeded")
