"""Create the first administrator interactively; no shared default password."""
import getpass,time,uuid
from .app import db,password

def main():
    with db() as c:
        if c.execute('SELECT 1 FROM users').fetchone():
            raise SystemExit('An account already exists; initialization refused.')
    name=input('Administrator username [admin]: ').strip() or 'admin'
    secret=getpass.getpass('New password (at least 12 characters): ')
    if len(secret)<12:raise SystemExit('Password must contain at least 12 characters.')
    if secret!=getpass.getpass('Confirm password: '):raise SystemExit('Passwords do not match.')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM users').fetchone():raise SystemExit('An account was created concurrently.')
        c.execute('INSERT INTO users VALUES(?,?,?,?,?)',(uuid.uuid4().hex,name,password(secret),'admin',time.time()))
    print('Administrator created. Configure workers from the platform.')

if __name__=='__main__':main()
