import os
import uvicorn

from .server import create_app

if __name__ == "__main__":
    os.umask(0o077)
    uvicorn.run(
        create_app(),
        host=os.getenv("CHECKIT_BIND", "127.0.0.1"),
        port=8080,
        proxy_headers=False,
        access_log=False,
        limit_concurrency=64,
    )
