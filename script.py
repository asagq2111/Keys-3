# -*- coding: utf-8 -*-

import argparse, os, re, sys
import pandas as pd

# ---- имена колонок из db_structure (порядок = контракт schema) ----
NAMES = {
    "users": ["id","name","email","password","is_verified","created_at","updated_at",
              "deleted_at","logout_at","trial_used_at","remna_id","remna_short_id",
              "referrer_user_id","referal_balance","role","referral_config_id",
              "dashamail_id","segment_id","ga4_client_id","is_was_guest","beta_tester",
              "appmetrica_device_id","appmetrica_profile_id"],
    "devices": ["id","user_id","device_identifier","device_name","client_type","os",
                "last_seen","in_sub","brand","fcm_push_token","hms_push_token",
                "push_tokens_updated_at"],
    "subscribe": ["id","user_id","product_id","expired_time","created_at","order_id",
                  "disabled_at","next_product_id","pre_payment","pre_payment_notification",
                  "next_period_id"],
    "orders": ["id","user_id","product_id","amount","status","created_at","updated_at",
               "pre_payment","trial","period_id","provider_id"],
    "product": ["id","name","gradient_color","limit_id","image_url","tap_url",
                "created_at","amount","currency"],
}
# ожидаемый тип ключевых колонок для валидации
EXPECT = {
    "users":   {"id":"int","email":"email","created_at":"date","trial_used_at":"date","role":"str"},
    "devices": {"user_id":"int","device_identifier":"uuid","os":"str","brand":"str"},
    "orders":  {"user_id":"int","status":"str","trial":"bool","created_at":"date","amount":"num"},
    "subscribe":{"user_id":"int","created_at":"date","product_id":"int"},
    "product": {"id":"int","name":"str","amount":"num"},
}
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-", re.I)

def col_type(s):
    s = s.dropna().astype(str).str.strip()
    if s.empty: return "empty"
    v = s.iloc[0]
    if UUID_RE.match(v): return "uuid"
    if "@" in v: return "email"
    if v in ("t","f","True","False","true","false"): return "bool"
    if re.match(r"^\d{2}\.\d{2}\.\d{4}", v) or re.match(r"^\d{4}-\d{2}-\d{2}", v): return "date"
    if re.match(r"^-?\d+(\.\d+)?$", v): return "num"
    return "str"

def load(path, names, inspect=False):
    if not os.path.exists(path):
        sys.exit(f"[FATAL] нет файла {path}")
    first = open(path, encoding="utf-8-sig").readline().strip()
    has_header = bool(first) and not first.split(";")[0].strip().isdigit() and not UUID_RE.match(first.split(";")[0])
    df = pd.read_csv(path, sep=";", header=0 if has_header else None,
                     names=None if has_header else names, dtype=str,
                     encoding="utf-8-sig", on_bad_lines="skip")
    df.columns = [c.strip().lower() for c in df.columns]
    # типы
    for c in df.columns:
        if any(k in c for k in ("_at","time")):
            df[c] = pd.to_datetime(df[c], format="mixed", errors="coerce")
        elif df[c].dropna().astype(str).str.strip().isin(["t","f"]).any():
            df[c] = df[c].map({"t":True,"f":False})
    if inspect:
        print(f"\n--- {os.path.basename(path)} ---")
        for c in df.columns:
            print(f"  {c:28s} {col_type(df[c]):6s} пример={str(df[c].dropna().iloc[0])[:30] if df[c].notna().any() else ''}")
    # валидация ключевых колонок
    for col, et in EXPECT.get(os.path.basename(path).split('.')[0], {}).items():
        if col not in df.columns:
            print(f"[WARN] {path}: колонка '{col}' отсутствует"); continue
        ft = col_type(df[col])
        ok = (et=="num" and ft in ("num","int")) or (et=="int" and ft in ("int","num")) or ft==et or ft=="empty"
        if not ok:
            print(f"[WARN] {path}: '{col}' ждали {et}, видим {ft} -> возможен сдвиг порядка, сверь --inspect")
    return df

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--data", default="."); ap.add_argument("--inspect", action="store_true")
    a = ap.parse_args()
    L = lambda n: load(os.path.join(a.data, n+".csv"), NAMES[n], a.inspect)
    users, devices, orders, product, subscribe = L("users"), L("devices"), L("orders"), L("product"), L("subscribe")

    print("\n================= ГИПОТЕЗА 1: мультиаккаунты на одном устройстве =================")
    d = devices.dropna(subset=["device_identifier","user_id"])
    g = d.groupby("device_identifier")["user_id"].nunique().sort_values(ascending=False)
    abusers = g[g > 1]
    tot_u = d["user_id"].nunique()
    print(f"Устройств всего: {g.size}, из них с >1 аккаунтом: {abusers.size} ({abusers.size/g.size:.1%})")
    print(f"Юзеров на 'мульти' устройствах: {d[d.device_identifier.isin(abusers.index)].user_id.nunique()} из {tot_u} ({d[d.device_identifier.isin(abusers.index)].user_id.nunique()/tot_u:.1%})")
    print("Топ-10 устройств по числу аккаунтов:\n", abusers.head(10).to_string())
    # косвенный признак в users: временные почты
    if "email" in users.columns:
        tmp = users["email"].astype(str).str.contains("temp-mail|trashmail|guerrilla|10minut|disposable", case=False, na=False)
        print(f"Юзеров с временной почтой: {tmp.sum()} ({tmp.mean():.1%})")

    print("\n================= ГИПОТЕЗА 2: триал как двигатель покупок =================")
    o = orders.dropna(subset=["user_id","status"]).copy()
    o["is_paid"] = (o["status"].astype(str).str.lower()=="paid")
    o["is_trial"] = o["trial"].astype(bool)
    trial_users = set(o.loc[o["is_trial"] & o["is_paid"], "user_id"])          # активировали триал
    paid_users  = set(o.loc[~o["is_trial"] & o["is_paid"], "user_id"])         # купили платный
    conv = trial_users & paid_users
    print(f"Юзеров с активированным триалом: {len(trial_users)}")
    print(f"Из них купили платный тариф: {len(conv)} ({len(conv)/max(len(trial_users),1):.1%})")
    print(f"Купили БЕЗ триала: {len(paid_users - trial_users)} ({len(paid_users - trial_users)/max(len(paid_users),1):.1%} от всех покупателей)")
    # время триал -> покупка
    t1 = o[o["is_trial"] & o["is_paid"]].groupby("user_id")["created_at"].min()
    t2 = o[~o["is_trial"] & o["is_paid"]].groupby("user_id")["created_at"].min()
    diff = (t2 - t1).dropna().dt.days
    if len(diff): print(f"Дней от триала до покупки: медиана={diff.median():.0f}, среднее={diff.mean():.1f}")

    print("\nГотово.")

if __name__ == "__main__":
    main()