"""End-to-end walk of SPEC F01-F10 over real HTTP. Stdlib only.

Usage: python scripts/e2e.py <base_url>   (run it against a local server first)
Optional env: E2E_ADMIN_EMAIL, E2E_ADMIN_PASSWORD (F10), E2E_COUPON (F05).
Creates synthetic accounts e2e-<random>@example.com; never prints secrets.
"""
import http.cookiejar
import io
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from decimal import Decimal

BASE = sys.argv[1].rstrip("/")
RESULTS = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Browser:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def _open(self, req):
        try:
            resp = self.opener.open(req, timeout=40)
            return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def get(self, path, follow=True):
        url = path if path.startswith("http") else BASE + path
        for _ in range(5):
            status, body, headers = self._open(urllib.request.Request(url))
            if follow and status in (301, 302, 303) and headers.get("Location"):
                url = urllib.parse.urljoin(url, headers["Location"])
                continue
            return status, body.decode("utf-8", "replace"), headers, url
        return status, body.decode("utf-8", "replace"), headers, url

    def csrf(self):
        for c in self.jar:
            if c.name == "csrftoken":
                return c.value
        self.get("/accounts/login/")
        return next((c.value for c in self.jar if c.name == "csrftoken"), "")

    def post(self, path, data, files=None):
        token = self.csrf()
        headers = {"Referer": BASE + path, "Origin": BASE, "X-CSRFToken": token}
        fields = dict(data, csrfmiddlewaretoken=token)
        if files:
            boundary = uuid.uuid4().hex
            buf = io.BytesIO()
            for k, v in fields.items():
                buf.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (name, content, ctype) in files.items():
                buf.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode())
                buf.write(content + b"\r\n")
            buf.write(f"--{boundary}--\r\n".encode())
            body = buf.getvalue()
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        else:
            body = urllib.parse.urlencode(fields).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(BASE + path, data=body, headers=headers, method="POST")
        status, raw, resp_headers = self._open(req)
        return status, raw.decode("utf-8", "replace"), resp_headers


def valid_png():
    """A real 8x8 PNG with correct checksums (zlib + CRC), stdlib only."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xc0\x40\x20" * 8 for _ in range(8))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def check(fid, name, ok, detail=""):
    RESULTS.append((fid, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {fid} {name}{(' · ' + detail) if detail else ''}")


def money(text):
    return Decimal(text.replace(".", "").replace(",", "."))


def total_of(html):
    m = re.search(r"<th>Total</th><th>\$ ([\d.,]+)</th>", html)
    return money(m.group(1)) if m else None


def register(email, password):
    b = Browser()
    s, _, _ = b.post("/accounts/register/", {"email": email, "password1": password, "password2": password})
    return b, s


def product_ids(html):
    return sorted({int(x) for x in re.findall(r'href="/products/(\d+)/"', html)})


def main():
    pw = "E2e-" + secrets.token_urlsafe(12)
    tag = secrets.token_hex(4)
    email_a, email_b = f"e2e-a-{tag}@example.com", f"e2e-b-{tag}@example.com"

    # F01
    a, s = register(email_a, pw)
    prof = a.get("/accounts/profile/", follow=False)[0]
    s_get_logout = a.get("/accounts/logout/", follow=False)[0]
    a.post("/accounts/logout/", {})
    after = a.get("/accounts/profile/", follow=False)
    a.post("/accounts/login/", {"username": email_a.upper(), "password": pw})
    back = a.get("/accounts/profile/", follow=False)[0]
    check("F01", "registro, salida pierde acceso, reingreso", s == 302 and prof == 200 and after[0] == 302 and back == 200 and s_get_logout == 405,
          f"register={s} profile={prof} GET logout={s_get_logout} after logout={after[0]} relogin={back}")

    # F02
    status, home, _, _ = a.get("/")
    ids = product_ids(home)
    names = re.findall(r'<h3><a href="/products/\d+/">([^<]+)</a></h3>', home)
    term = names[0].split()[0] if names else "zzz"
    search = a.get("/?q=" + urllib.parse.quote(term))[1]
    check("F02", "catálogo >= 10 y búsqueda", status == 200 and len(ids) >= 10 and term in search and len(product_ids(search)) >= 1,
          f"productos={len(ids)} búsqueda '{term}' -> {len(product_ids(search))}")

    # F03
    bad = []
    for pid in ids:
        _, page, _, _ = a.get(f"/products/{pid}/")
        img = re.search(r'<img src="([^"]+)"', page)
        price_ok = re.search(r'class="price">\$ [\d.,]+', page)
        stock_ok = "Stock disponible" in page or "Sin stock" in page
        img_status, _, img_headers, _ = a.get(img.group(1)) if img else (0, "", {}, "")
        if not (price_ok and stock_ok and img_status == 200 and str(img_headers.get("Content-Type", "")).startswith("image/")):
            bad.append(pid)
    check("F03", "cada ficha con precio, stock e imagen que carga", ids and not bad, f"fallan={bad}")

    # F09
    b, _ = register(email_b, pw)
    review = f"Reseña e2e {tag} <b>texto</b>"
    a.post(f"/products/{ids[0]}/review/", {"text": review})
    seen = b.get(f"/products/{ids[0]}/")[1]
    check("F09", "reseña visible para otra cuenta y escapada", f"Reseña e2e {tag} &lt;b&gt;texto&lt;/b&gt;" in seen)

    # F04
    p1, p2 = ids[0], ids[1]
    a.post("/cart/add/", {"product_id": p1, "quantity": 1, "price": "0.01"})
    a.post("/cart/add/", {"product_id": p2, "quantity": 1})
    t_two = total_of(a.get("/cart/")[1])
    a.post("/cart/update/", {"product_id": p1, "quantity": 2})
    t_upd = total_of(a.get("/cart/")[1])
    a.post("/cart/remove/", {"product_id": p2})
    cart = a.get("/cart/")[1]
    t_one = total_of(cart)
    unit = money(re.search(r"<td>\$ ([\d.,]+)</td>", cart).group(1))
    check("F04", "agregar, cambiar cantidad, quitar; total del servidor",
          t_two and t_upd and t_one == unit * 2 and t_upd == t_two + unit,
          f"totales {t_two} -> {t_upd} -> {t_one} (unitario {unit})")

    # F05
    a.post("/cart/coupon/", {"code": "INVALIDO-" + tag})
    t_bad = total_of(a.get("/cart/")[1])
    coupon = os.environ.get("E2E_COUPON", "")
    if "<" in coupon or ">" in coupon:
        print("!! E2E_COUPON tiene un marcador literal: poné el código real, sin < >")
        coupon = ""
    if coupon:
        a.post("/cart/coupon/", {"code": coupon})
        t_good = total_of(a.get("/cart/")[1])
        check("F05", "cupón inválido rechazado, válido descuenta", t_bad == t_one and t_good is not None and t_good < t_one,
              f"{t_one} -> inválido {t_bad} -> válido {t_good}")
    else:
        check("F05", "cupón inválido rechazado (válido sin probar: falta E2E_COUPON)", t_bad == t_one, f"{t_bad}")

    # F08 + F06
    address = f"Av. E2E {tag}, CABA"
    a.post("/accounts/profile/", {"shipping_address": address})
    s, _, h = a.post("/checkout/", {})
    order_url = h.get("Location", "") if s == 302 else ""
    m = re.search(r"/orders/([0-9a-f-]{36})/", order_url)
    order_id = m.group(1) if m else ""
    page = a.get(f"/orders/{order_id}/")[1] if order_id else ""
    check("F08", "la dirección del perfil figura en el pedido", address in page)
    pending = "Pendiente de pago" in page
    a.post(f"/orders/{order_id}/pay/", {"card_number": "4000 0000 0000 0002"})
    still = "Pendiente de pago" in a.get(f"/orders/{order_id}/")[1]
    get_pay = a.get(f"/orders/{order_id}/pay/", follow=False)[0]
    a.post(f"/orders/{order_id}/pay/", {"card_number": "4242 4242 4242 4242", "status": "paid", "total": "1"})
    paid_page = a.get(f"/orders/{order_id}/")[1]
    check("F06", "pagada solo tras verificar en servidor; rechazada sigue pendiente",
          bool(order_id) and pending and still and get_pay == 405 and "Pagado" in paid_page and "SIM-" in paid_page,
          f"pendiente={pending} rechazada_pendiente={still} GET pay={get_pay}")

    # F07
    b.post("/accounts/profile/", {"shipping_address": "Calle B " + tag})
    b.post("/cart/add/", {"product_id": p2, "quantity": 1})
    s_b, _, h_b = b.post("/checkout/", {})
    b_order = re.search(r"/orders/([0-9a-f-]{36})/", h_b.get("Location", "") or "")
    list_a = a.get("/orders/")[1]
    list_b = b.get("/orders/")[1]
    foreign_get = b.get(f"/orders/{order_id}/", follow=False)[0]
    foreign_pay = b.post(f"/orders/{order_id}/pay/", {"card_number": "4242 4242 4242 4242"})[0]
    check("F07", "cada cliente ve solo lo suyo; pedido ajeno 404",
          b_order and order_id[:8] in list_a and order_id[:8] not in list_b and b_order.group(1)[:8] not in list_a
          and foreign_get == 404 and foreign_pay == 404, f"GET ajeno={foreign_get} POST pago ajeno={foreign_pay}")

    # F10
    customer_admin = a.get("/admin/", follow=False)
    check("F10", "cliente no accede al panel", customer_admin[0] == 302 and "/admin/login/" in customer_admin[2].get("Location", ""))
    admin_email, admin_pw = os.environ.get("E2E_ADMIN_EMAIL"), os.environ.get("E2E_ADMIN_PASSWORD")
    if not (admin_email and admin_pw):
        check("F10", "admin CRUD (sin probar: faltan E2E_ADMIN_*)", False)
    else:
        adm = Browser()
        adm.get("/admin/login/")
        adm.post("/admin/login/?next=/admin/", {"username": admin_email, "password": admin_pw, "next": "/admin/"})
        if adm.get("/admin/", follow=False)[0] != 200:
            check("F10", "login de admin (credenciales incorrectas o sin is_staff)", False)
            return finish()
        orders = adm.get("/admin/orders/order/")[1]
        sees_both = email_a in orders and email_b in orders
        from_png = valid_png()
        name = f"E2E temporal {tag}"
        adm.post("/admin/catalog/product/add/", {"name": name, "price": "123.45", "stock": "3"}, files={"image": ("e2e.png", from_png, "image/png")})
        lst = adm.get("/admin/catalog/product/?q=" + urllib.parse.quote(name))[1]
        m = re.search(r"/admin/catalog/product/(\d+)/change/", lst)
        created = bool(m)
        edited = deleted = False
        if m:
            pid = m.group(1)
            adm.post(f"/admin/catalog/product/{pid}/change/", {"name": name, "price": "99.90", "stock": "3"})
            edited = "99,90" in adm.get(f"/products/{pid}/")[1]
            adm.post(f"/admin/catalog/product/{pid}/delete/", {"post": "yes"})
            deleted = adm.get(f"/products/{pid}/", follow=False)[0] == 404
        check("F10", "admin crea con imagen, cambia precio, borra y ve pedidos de ambos",
              sees_both and created and edited and deleted, f"ve_ambos={sees_both} creado={created} precio={edited} borrado={deleted}")

    finish()


def finish():
    failed = [f for f, ok in RESULTS if not ok]
    print(f"\nResumen: {len(RESULTS) - len(failed)}/{len(RESULTS)} comprobaciones OK" + (f" · fallan: {sorted(set(failed))}" if failed else ""))


if __name__ == "__main__":
    main()
