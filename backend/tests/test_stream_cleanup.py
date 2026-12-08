"""用明确的模拟传输复现 AnyIO 断连取消，仅测试网关清理语义。"""

import anyio
import pytest
from backend import gateway, store
from backend.schemas import ModelConfig


def test_cancelled_sse_releases_upstream(monkeypatch):
    """在 AnyIO 取消作用域中关闭 SSE，所有连接和活动计数都必须复位。"""
    flags = {"response_closed": False, "client_closed": False, "records": 0}

    class Response:
        """可取消的模拟 SSE 响应，无任何模型语义。"""
        status_code = 200

        async def aiter_lines(self):
            """给出首个 SSE 行后阻塞，供测试精确触发断连。"""
            yield 'data: {"choices":[{"delta":{"content":"transport fixture"}}]}'
            await anyio.sleep_forever()

        async def aclose(self):
            """主动让出执行权，确保能复现取消中的清理问题。"""
            await anyio.sleep(0)
            flags["response_closed"] = True

    class Client:
        """记录关闭行为的测试传输。"""
        def __init__(self, **kwargs):
            """忽略生产 httpx 配置参数。"""

        def build_request(self, *args, **kwargs):
            """不构建真实网络请求。"""
            return None

        async def send(self, *args, **kwargs):
            """返回模拟传输响应。"""
            return Response()

        async def aclose(self):
            """记录底层客户端释放。"""
            await anyio.sleep(0)
            flags["client_closed"] = True

    def record(*args):
        """记录清理完成后的测量写入次数。"""
        flags["records"] += 1

    monkeypatch.setattr(store, "get_config", ModelConfig)
    monkeypatch.setattr(gateway, "identity", lambda _: True)
    monkeypatch.setattr(gateway.httpx, "AsyncClient", Client)
    monkeypatch.setattr(gateway, "record_request", record)
    gateway.active_requests = 0

    async def exercise():
        """复用 Starlette 使用的 AnyIO 取消方式。"""
        response = await gateway.completion({"model": ModelConfig().model_id, "messages": [{"role": "user", "content": "fixture"}], "stream": True})

        async def consume():
            """持续消费到取消。"""
            async for _ in response.body_iterator:
                pass

        async with anyio.create_task_group() as group:
            group.start_soon(consume)
            await anyio.sleep(0.01)
            group.cancel_scope.cancel()

    anyio.run(exercise)
    assert flags == {"response_closed": True, "client_closed": True, "records": 1}
    assert gateway.active_requests == 0
