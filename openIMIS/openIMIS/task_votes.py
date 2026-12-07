import importlib
import logging

from core.services.utils import output_exception
from django.core.exceptions import ValidationError
from tasks_management.services import TaskService

logger = logging.getLogger(__name__)
on_task_resolve = importlib.import_module("tasks_management.signals.on_task_resolve")


def own_verdict(user, incoming_status):
    if not isinstance(incoming_status, dict):
        raise ValidationError("tasks_management: business_status must be an object keyed by user id")
    own_key = str(user.id)
    ignored = [key for key in incoming_status if key != own_key]
    if ignored:
        logger.warning(
            "tasks_management: resolve by user %s ignored business_status entries of other users %s",
            own_key, ignored,
        )
    return {own_key: incoming_status[own_key]} if own_key in incoming_status else {}


_resolve_task = TaskService.resolve_task


def resolve_task(self, obj_data):
    try:
        status = own_verdict(self.user, obj_data.get("business_status"))
    except ValidationError as exc:
        return output_exception(model_name=self.OBJECT_TYPE.__name__, method="resolve", exception=exc)
    return _resolve_task(self, {**obj_data, "business_status": status})


def current_executor_ids(task):
    return {
        str(user_id) for user_id in task.task_group.taskexecutor_set.filter(
            task_group__is_deleted=False, is_deleted=False,
        ).values_list("user_id", flat=True)
    }


def executor_verdicts(task):
    executor_ids = current_executor_ids(task)
    return [verdict for key, verdict in (task.business_status or {}).items() if key in executor_ids]


def resolve_task_all(task, user):
    verdicts = executor_verdicts(task)
    if "FAILED" in verdicts:
        TaskService(user).complete_task({"id": task.id, "failed": True})
    n_of_approves = sum(map("APPROVED".__eq__, verdicts))
    n_of_executors = len(current_executor_ids(task))
    if not n_of_executors:
        logger.warning("No valid executors of task with policy ALL %s", str(task.uuid))
    if n_of_approves == n_of_executors:
        TaskService(user).complete_task({"id": task.id})


def resolve_task_any(task, user):
    verdicts = executor_verdicts(task)
    if "FAILED" in verdicts:
        TaskService(user).complete_task({"id": task.id, "failed": True})
    if "APPROVED" in verdicts:
        TaskService(user).complete_task({"id": task.id})


TaskService.resolve_task = resolve_task
on_task_resolve.resolve_task_all = resolve_task_all
on_task_resolve.resolve_task_any = resolve_task_any
