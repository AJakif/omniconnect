# omniconnect (Python SDK)

A thin client for the [OmniConnect](https://github.com/AJakif/omniconnect) REST API.
It contains no provider logic, so it cannot drift from the server.

```python
from omniconnect import OmniConnect, NotConnected

oc = OmniConnect("http://localhost:8080", api_key="...")

url = oc.connect_url("google", end_user="alice")      # send the user here once
mail = oc.mail("google", "alice")                       # "microsoft" works identically
for m in mail.search("invoice").items:
    print(m.subject, m.sender, m.date)
print(mail.read(m.id).body_text)

files = oc.files("microsoft", "alice")
page = files.list()
data = files.read(page.items[0].id).content            # bytes
```

Errors are typed (`NotConnected`, `ReconnectRequired`, `RateLimited`, ...) and carry
`code`, `message`, `status`, `provider` and `retry_after`.
