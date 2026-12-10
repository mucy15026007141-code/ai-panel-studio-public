from .schemas import PublicError

MESSAGES = {
    "INVALID_INPUT": "请求格式无效。议题须为 1–200 个 Unicode 码点，专家人数须为 2 至 6 的整数，讨论 ID 须为 UUID。",
    "INVALID_CURSOR": "事件游标须为本场有效范围内的整数。",
    "DISCUSSION_NOT_FOUND": "找不到指定的讨论。",
    "INVALID_DISCUSSION_STATE": "当前讨论状态不允许执行此操作。",
    "MODEL_ERROR": "嘉宾生成失败，请稍后重试。",
    "MODEL_NOT_CONFIGURED": "后端尚未配置模型。",
    "MODEL_TIMEOUT": "模型响应超时，请稍后重试。",
    "DISCUSSION_INTERRUPTED": "讨论中断，已保留已提交的内容。",
    "INTERNAL_ERROR": "服务暂时无法完成请求，请稍后重试。",
}


def public_error(code: str) -> PublicError:
    return PublicError(code=code, message=MESSAGES.get(code, MESSAGES["INTERNAL_ERROR"]))


def discussion_error(code: str) -> PublicError:
    if code == "MODEL_ERROR":
        return PublicError(code=code, message="讨论的模型处理失败，已保留已提交的内容。")
    return public_error(code)


class DiscussionNotFound(Exception):
    pass


class InvalidDiscussionState(Exception):
    pass


class InvalidCursor(Exception):
    pass
