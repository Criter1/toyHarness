"""Wait for the serving health endpoint, with a bounded deadline."""

import time
from urllib.request import urlopen

end = time.monotonic() + 900
while time.monotonic() < end:
    try:
        with urlopen("http://127.0.0.1:18000/health", timeout=3) as response:
            if response.status == 200:
                print("READY", flush=True)
                break
    except OSError:
        pass
    time.sleep(5)
else:
    raise SystemExit("Server did not become healthy in 900 seconds")
