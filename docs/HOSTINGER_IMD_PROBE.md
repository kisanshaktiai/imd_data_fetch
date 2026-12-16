# Running the IMD probe from Hostinger Premium

This is a **read-only API test**. It does not connect to Supabase and does not change database data.

## 1. Pull this branch on Hostinger

From your Hostinger SSH terminal, enter your existing project folder and run:

~~~bash
git fetch origin
git checkout imd-hostinger-static-egress-fix
git pull origin imd-hostinger-static-egress-fix
~~~

If the repository is not yet cloned on Hostinger, clone it into a directory you control first. Do not put API keys in the Git repository.

## 2. Check Python and requests

~~~bash
python3 --version
python3 -m pip show requests
~~~

If the requests library is not installed and your hosting account permits user-level packages:

~~~bash
python3 -m pip install --user requests
~~~

If pip/package installation is blocked by the shared-hosting plan, stop and send the exact error. Do not try to install system packages or change server configuration.

## 3. Set the IMD key for this SSH session

~~~bash
read -rsp "Enter IMD API key: " IMD_API_KEY
echo
export IMD_API_KEY
~~~

The key is not printed by the probe. Avoid sharing terminal screenshots that reveal the command or key. You can unset it after testing:

~~~bash
unset IMD_API_KEY
~~~

## 4. Run a read-only probe

~~~bash
python3 scripts/imd_probe.py
~~~

The script checks the IMD-reported outbound IP, then makes GET requests to the official documented products: current weather, city forecast mapping, AWS mapping, district nowcast, district warnings, and district rainfall. It prints HTTP status, a payload count, and a limited JSON preview.

The current official product paths and query conventions are listed in the [IMD API reference](https://api.imd.gov.in/public/api_reference.html). The reference documents current_wx?id=StationId, cityforecast_mapping, aws_data_mapping, aws_data?sid=21 for Maharashtra, districtnowcast?id=1, districtwarning?id=573, and districtrainfall?id=164. Use IDs from the returned official mapping data; do not use synthetic district IDs.

## 5. Authentication header is not assumed

The repository previously hard-coded X-API-Key. IMD's public API reference documents product URLs and fields but does not specify the credential header name or token syntax. The portal homepage describes access as Secure JWT and controlled key-based consumption. The probe retains X-API-Key as a compatibility default but allows the exact account format to be set:

~~~bash
export IMD_API_AUTH_HEADER='Authorization'
export IMD_API_AUTH_PREFIX='Bearer '
python3 scripts/imd_probe.py --endpoint current_wx
~~~

Only use Authorization: Bearer if the IMD account instructions or IMD support confirm that format. Otherwise use the exact header name/value format issued for your account. Do not send your key to an untrusted party. If the format is not stated in your approval message, ask IMD API support (sankar.nath@imd.gov.in or kavita.navria@imd.gov.in; 011-24344320) to confirm the header name, token format, and whether the supplied key is itself a JWT.

To test one endpoint only, use for example:

~~~bash
python3 scripts/imd_probe.py --endpoint aws_data --state-id 21
~~~

Or, after obtaining an official station ID from the mapping response:

~~~bash
python3 scripts/imd_probe.py --endpoint current_wx --station-id YOUR_OFFICIAL_STATION_ID
~~~

## 6. Interpret results

- **HTTP 200 with records:** the specific product is reachable and returned data from the Hostinger egress environment.
- **HTTP 401:** credential value, header name, or token format is not accepted.
- **HTTP 403 with IP-not-authorized text:** ask IMD to whitelist the exact IP printed by the script.
- **HTTP 403 without IP text:** also check product entitlement/account permissions.
- **HTTP 404:** verify the base URL/path against the current IMD reference and your account's enabled APIs.
- **Connection/DNS/TLS error:** network or hosting egress issue, not a Supabase problem.

## Important production boundary

This probe deliberately does not write data to Supabase. A successful probe establishes data retrieval only. It does not validate the existing transform models or Supabase table schema. Production ingestion should be enabled only after we capture actual successful response samples, map official IDs, validate field semantics, and test the intended database mapping separately.
