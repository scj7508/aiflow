"""路由层共享依赖：客户归属校验。

安全模型（04 文档 §2）：租户从 JWT 推导，客户从 URL/查询参数传入并校验归属；
客户不存在或不属于当前租户一律 404，不泄露存在性。
"""

from fastapi import HTTPException

from .models import Client


def get_owned_client(db, tenant_id: int, client_id: int) -> Client:
    row = db.query(Client).filter(Client.id == client_id, Client.tenant_id == tenant_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="客户不存在")
    return row
