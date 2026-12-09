import logging
import secrets

from sqlalchemy.orm import Session

from .. import config, security
from ..database import SessionLocal
from ..models import Category, Client, Tenant, User

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES = [
    ("房租,租金,物业", "房租物业", "高"),
    ("差旅,高铁,机票,住宿,火车票", "差旅费", "高"),
    ("办公,文具,耗材,打印", "办公费", "中"),
    ("货款,服务费,回款,结算", "主营业务收入", "高"),
    ("退款,退货", "往来冲销", "中"),
    ("工资,薪酬,社保,公积金", "人员薪酬", "高"),
    ("餐饮,招待,业务招待", "业务招待费", "中"),
    ("快递,物流,运费", "运输费", "中"),
]


def seed_defaults():
    db: Session = SessionLocal()
    try:
        tenant = db.query(Tenant).first()
        if tenant is None:
            tenant = Tenant(name="默认代账机构")
            db.add(tenant)
            db.flush()

        if db.query(Client).count() == 0:
            db.add(Client(tenant_id=tenant.id, name="示例客户企业"))

        if db.query(User).count() == 0:
            # 初始密码不再硬编码：环境变量优先，否则随机生成并落盘，首次登录强制改密
            seed_pwd = config.SEED_ADMIN_PASSWORD
            if not seed_pwd:
                seed_pwd = f"Aiflow@{secrets.token_urlsafe(9)}"
                secret_path = config.DATA_DIR / ".seed_password"
                secret_path.write_text(seed_pwd, encoding="utf-8")
                logger.warning(
                    "初始管理员密码已随机生成并写入 %s，请立即登录后修改：%s",
                    secret_path, seed_pwd,
                )
            db.add(
                User(
                    tenant_id=tenant.id,
                    username="admin",
                    password_hash=security.hash_password(seed_pwd),
                    display_name="系统管理员",
                    role="admin",
                    must_change_password=True,
                )
            )

        if db.query(Category).count() == 0:
            for keywords, category, priority in DEFAULT_CATEGORIES:
                db.add(
                    Category(
                        tenant_id=tenant.id,
                        keywords=keywords,
                        category=category,
                        priority=priority,
                    )
                )
        db.commit()
    finally:
        db.close()
