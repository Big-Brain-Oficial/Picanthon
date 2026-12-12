import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
threads = 4
timeout = 30
worker_tmp_dir = "/dev/shm"
# Sin access log propio: Railway ya registra HTTP y las URLs pueden traer referencias de pago.
accesslog = None
errorlog = "-"
