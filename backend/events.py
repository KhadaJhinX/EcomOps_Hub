"""全局事件总线实例（任务状态 / 业务事件的实时回传通道）。"""

from .webframework import EventBus

bus = EventBus(capacity=800)
