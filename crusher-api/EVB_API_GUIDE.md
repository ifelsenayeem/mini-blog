# Sending weighments to the crusher

For the EVB technical team. EVB sends each weighment to our server over HTTPS.

    POST https://api.yourcompany.in/api/v1/weighments
    Content-Type: application/json
    X-Sender: evb
    X-Timestamp: <seconds since 1970, UTC>
    X-Signature: <see below>

We accept requests only from your fixed IP address, so please tell us which address you send from.

## Signing each request

We give you a secret. Never send it; use it to sign:

    X-Signature = HMAC-SHA256( key = secret, message = X-Timestamp + "." + body ), in hex

`body` is the exact bytes of the request body (UTF-8). The computer's clock must be right to within 5 minutes.
C#:

    string body = json;                       // send exactly this text
    string ts = DateTimeOffset.UtcNow.ToUnixTimeSeconds().ToString();
    string sig;
    using (var h = new HMACSHA256(Encoding.UTF8.GetBytes(secret)))
        sig = BitConverter.ToString(h.ComputeHash(Encoding.UTF8.GetBytes(ts + "." + body))).Replace("-", "").ToLower();

    var req = new HttpRequestMessage(HttpMethod.Post, url);
    req.Headers.Add("X-Sender", "evb");
    req.Headers.Add("X-Timestamp", ts);
    req.Headers.Add("X-Signature", sig);
    req.Content = new StringContent(body, Encoding.UTF8, "application/json");

To check your code: secret `test-secret-test-secret-test-1234`, timestamp `1798800000`, body `{"records":[]}` must give

    c9aac414bb0f7f9929e27f84dde4d3812c6b43b42a0a11554b22f8abdb9c1265

## When to send

1. After the first weight: `record_type` = `PENDING`.
2. After the second weight: the same ticket as `REGULAR` (or `MISC`).
3. If it is cancelled: the same ticket as `CANCELED`.
4. If a finished ticket is corrected in EVB: send it again.

Only step 2 is essential. Several tickets can go in one request (up to 1000), so past data can be sent the same way.

## Example

    {"records": [{
      "sr_no": 1001, "record_type": "REGULAR", "vehicle_no": "KA01AB1234",
      "weight_unit": "t", "gross_weight": 60.50, "tare_weight": 15.00, "net_weight": 45.50,
      "in_time": "2026-11-30T23:21:39", "out_time": "2026-11-30T23:31:55",
      "product": "GSB", "customer": "EXAMPLE BUILDERS", "payment": "CREDIT",
      "transporter": "EXAMPLE TRANSPORT", "dc_no": "5001",
      "destination": "EXAMPLE SITE", "amount": 0
    }]}

## Fields

| Field | EVB column | Needed | Notes |
|---|---|---|---|
| `sr_no` | SR NO | always | whole number |
| `record_type` | which list it is on | always | `PENDING`, `REGULAR`, `MISC` or `CANCELED` |
| `vehicle_no` | REG NO | always | |
| `weight_unit` | | always | `t` or `kg`. EVB reports use tonnes for regular tickets and kg for the others, so please state it |
| `gross_weight`, `tare_weight`, `net_weight` | GROSS, TARE, NET WT | all three for `REGULAR` and `MISC`; gross or tare for `PENDING` | |
| `in_time` | IN | always | `YYYY-MM-DDTHH:MM:SS`, Indian time. Must stay the same each time a ticket is sent |
| `out_time` | OUT | for `REGULAR` and `MISC` | same format |
| `product`, `customer`, `transporter`, `dc_no`, `destination`, `permit_no` | same names | optional | text |
| `payment` | PAYMENT / PMT | optional | `CASH` or `CREDIT` |
| `amount` | AMT | optional | rupees |
| `extra` | TR KM, TR RATE, TR VALUE, anything else | optional | an object, e.g. `{"transport_km": 12}` |

A field left out keeps the value sent earlier. A field sent as `null` or `""` is cleared.

## Reply

    {"counts": {"created": 1},
     "results": [{"index": 0, "sr_no": 1001, "id": "1001-20261130", "status": "created", "warnings": []}]}

| HTTP code | Meaning | What to do |
|---|---|---|
| 200 | everything was handled | nothing |
| 207 | some records were rejected | read `errors` in `results`, fix those, send them again |
| 422 | every record was rejected | the same |
| 400, 413 | not valid JSON / too large | fix the request |
| 401 | signature wrong, or clock off | check the signature and the computer's clock |
| 403 | address not allowed | tell us your IP address |
| 409 | this exact request already arrived | nothing; to retry, sign again with a new timestamp |
| 429 | more than 120 requests in a minute | wait a minute, then send again |
| 5xx, timeout, no connection | not stored | **keep the record and send it again later** |

Sending the same ticket again (newly signed) is always safe: the second reply says `unchanged`. `ignored` means the ticket is already
finished or cancelled. `warnings` are for us; the record is stored. `counts` lists only the results that occurred.
