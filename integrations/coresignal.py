import argparse
import getpass
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser()
target = parser.add_mutually_exclusive_group(required=True)
target.add_argument("--website", help="Company domain, e.g. razorpay.com")
target.add_argument("--name", help="Company name, e.g. Razorpay")
target.add_argument("--check-key", action="store_true", help="test access with a free company search")
args = parser.parse_args()

api_key = getpass.getpass("Coresignal API key: ").strip()
if not api_key:
    sys.exit("An API key is required.")

base_url = "https://api.coresignal.com/cdapi/v2/company_multi_source"

def call_api(path, params=None, body=None):
    url = base_url + path
    if params:
        url += "?" + urlencode(params, doseq=True)
    headers = {"apikey": api_key, "Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers), timeout=20) as response:
            credits = response.headers.get("x-credits-remaining")
            if credits is not None:
                print(f"Credits remaining: {credits}", file=sys.stderr)
            return json.load(response)
    except HTTPError as error:
        messages = {
            401: "Check your API key.",
            402: "Check your remaining trial credits in the Coresignal dashboard.",
            403: "Access denied. Check the server response below.",
            404: "No matching record. Check the company name or domain.",
            429: "Rate limit reached. Wait briefly and rerun.",
        }
        print(f"Coresignal HTTP {error.code} on {path}. {messages.get(error.code, error.reason)}", file=sys.stderr)
        with error:
            detail = error.read(1024).decode("utf-8", errors="replace")
        detail = " ".join(detail.replace(api_key, "[redacted]").split())
        detail = "".join(char for char in detail if char.isprintable())
        if detail:
            print(f"Server response: {detail}", file=sys.stderr)
        response_headers = error.headers or {}
        request_id = response_headers.get("x-request-id") or response_headers.get("x-amzn-requestid")
        if request_id:
            print(f"Request ID: {request_id}", file=sys.stderr)
        sys.exit(1)
    except (URLError, TimeoutError) as error:
        sys.exit(f"Could not reach Coresignal: {error}")

def company_search(name):
    return {"query": {"match": {"company_name": {"query": name, "operator": "and"}}}}


if args.check_key:
    call_api("/search/es_dsl", body=company_search("Razorpay"))
    print("Coresignal accepted the key for standard Multi-source Company Search.")
    sys.exit(0)

params = {
    "bundle": "company_intelligence",
    "fields": ["company_name", "website", "competitors", "competitors_websites"],
}
if args.website:
    record = call_api("/enrich", params={**params, "website": args.website})
else:
    matches = call_api("/search/es_dsl/preview", body=company_search(args.name))
    if not matches:
        sys.exit("No name matches. Try --website with the company's domain.")
    for number, company in enumerate(matches, 1):
        print(f"{number}. {company.get('company_name')} | "
              f"{company.get('website') or 'No website listed'} | "
              f"{company.get('hq_country') or 'Country unknown'}", file=sys.stderr)
    print("Select a company number, or press Enter to exit: ", end="", file=sys.stderr, flush=True)
    with open("/dev/tty") as terminal:
        choice = terminal.readline().strip()
    if not choice.isdecimal() or not 1 <= int(choice) <= len(matches):
        sys.exit("No company selected.")
    company_id = matches[int(choice) - 1]["id"]
    record = call_api(f"/collect/{company_id}", params=params)

print(json.dumps({
    "company": record.get("company_name"),
    "website": record.get("website"),
    "competitors": record.get("competitors") or [],
    "competitor_websites": record.get("competitors_websites") or [],
}, indent=2, ensure_ascii=False))
