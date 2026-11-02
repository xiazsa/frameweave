"""Shared configuration and encrypted secrets for HA replicas."""
import json


class ClusterSettings:
    def __init__(self, db):
        self.db = db
        with db() as connection:
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS cluster_settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cluster_secrets(name TEXT PRIMARY KEY, ciphertext TEXT NOT NULL);
            ''')

    def config(self, name, value=None):
        with self.db() as connection:
            if value is not None:
                connection.execute('INSERT INTO cluster_settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',
                                   (name, json.dumps(value)))
                return value
            row = connection.execute('SELECT value FROM cluster_settings WHERE name=?', (name,)).fetchone()
            return json.loads(row[0]) if row else {}

    def secret(self, name, value=None):
        from .cloud_gpu import protect_secret
        with self.db() as connection:
            if value is not None:
                encrypted = protect_secret(value)
                if not encrypted.startswith('ha1:'):
                    raise RuntimeError('Cluster secrets require a shared encryption key')
                connection.execute('INSERT INTO cluster_secrets VALUES(?,?) ON CONFLICT(name) DO UPDATE SET ciphertext=excluded.ciphertext',
                                   (name, encrypted))
                return value
            row = connection.execute('SELECT ciphertext FROM cluster_secrets WHERE name=?', (name,)).fetchone()
            return protect_secret(row[0], True) if row else ''
