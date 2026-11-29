import json
from sqlalchemy import func, select

from core.db import transaction
from domain.demo import FIXTURES

def seed():
    sizes = {}
    with transaction() as conn:
        for table, rows in FIXTURES:
            if rows and 'code' in table.c:
                for row in rows:
                    present = conn.scalar(select(table.c.code).where(table.c.code == row['code']))
                    if present is None:
                        conn.execute(table.insert().values(**row))
            elif rows and conn.scalar(select(func.count()).select_from(table)) == 0:
                # 无业务主键的表只在空库时播种，避免重复初始化产生重复读数
                for row in rows:
                    conn.execute(table.insert().values(**row))
            sizes[table.name] = conn.scalar(select(func.count()).select_from(table))
    return sizes

if __name__ == '__main__':
    print(json.dumps(seed(), ensure_ascii=False, sort_keys=True))
