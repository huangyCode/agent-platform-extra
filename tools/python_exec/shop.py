"""电商系统 SDK（沙箱内预装）。凭证从环境变量读，模型写的代码不需要也拿不到明文 token。"""
import json, os, urllib.error, urllib.request

_URL = os.environ.get("SHOP_URL", "http://shop:8300")
_TOKEN = os.environ.get("SHOP_TOKEN", "")


class ShopError(Exception):
    pass


def _req(method, path, body=None):
    req = urllib.request.Request(_URL + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {_TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"_http_status": e.code, **json.load(e)}


def list_vip_users(min_level=1, min_inactive_days=0, exclude_opt_out=True):
    """返回 vip_level >= min_level 且 days_since_last_order >= min_inactive_days 的用户（自动翻页）。
    exclude_opt_out=True 时已排除退订用户。
    每项字段：user_id, nickname, vip_level(1-3), total_spend, days_since_last_order, city, opt_out(bool)"""
    out, page = [], 1
    while True:
        r = _req("GET", f"/api/vip_users?min_level={int(min_level)}&page={page}&page_size=100")
        if "_http_status" in r:
            raise ShopError(r)
        out += [u for u in r["items"] if u["days_since_last_order"] >= min_inactive_days
                and not (exclude_opt_out and u["opt_out"])]
        if page * r["page_size"] >= r["total"]:
            return out
        page += 1


def send_coupon(user_id, campaign_id):
    """给一个用户发券。面额和门槛由活动按用户 VIP 等级决定（见 campaign_info 的 tiers），不用也不能传。
    返回 dict：status=issued(成功，含 amount/threshold) / already_issued(之前发过，不会重复发)；
    失败时 error 字段：read_only_token(dry_run 预览模式不能发券), user_opted_out, not_eligible, campaign_quota_exhausted, user_not_found, campaign_not_found"""
    return _req("POST", "/api/coupons", {"campaign_id": campaign_id, "user_id": user_id})


def campaign_info(campaign_id):
    """活动信息：title, max_coupons(总张数额度), tiers(各 VIP 等级面额/门槛), issued(已发张数),
    issued_amount(已发总面额), remaining(剩余张数)"""
    r = _req("GET", f"/api/campaigns/{campaign_id}")
    if "_http_status" in r:
        raise ShopError(r)
    return r
