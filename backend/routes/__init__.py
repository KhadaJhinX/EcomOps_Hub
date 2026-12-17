"""路由注册入口。"""

from . import ai, dashboard, data, kg, products, settings, tasks


def register(app) -> None:
    for module in (dashboard, products, ai, tasks, data, settings, kg):
        module.register(app)
