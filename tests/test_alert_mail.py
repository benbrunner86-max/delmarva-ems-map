import asyncio, time
from scanmap.feeds import AlertMailFeed
def got(subject, body):
    f = AlertMailFeed("u", "p"); f._read = lambda: [{"id": "1", "from": "Talbot County Citizen Alert <noreply@everbridge.net>", "subject": subject, "body": body, "time": time.time()}]
    return asyncio.run(f.fetch())
def test_account_mail_never_becomes_a_report():
    for s, b in (("Your Everbridge Community Verification Code", "Your code is 123456. Talbot County"), ("Welcome to Talbot County Citizen Alert", "Thank you for registering"), ("Talbot County Citizen Alert", "Reset your password here"), ("Please confirm your email", "Easton")): assert got(s, b) == [], s
def test_alerts_do():
    for s, b in (("Road Closure", "Talbot County: US 50 eastbound closed at Chapel Rd in Easton for a serious crash. Avoid the area."), ("Tornado Warning", "Talbot County until 5:15 PM")): r = got(s, b); assert len(r) == 1 and r[0].county == "Talbot"
