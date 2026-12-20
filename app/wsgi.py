"""Production entry point, e.g.:  gunicorn wsgi:app --workers 1 --threads 8 --bind 0.0.0.0:$PORT

Use ONE worker: the bus state lives in memory and the poller runs in a background
thread, so extra workers would each poll Samsara separately.
"""
import server

server.start()
app = server.app
