"""What is stored, how good the results are, and what models cost."""

from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel

from specdiff.api.access import App, ModelInUse, Tenant, model_in_use, search_model_in_use
from specdiff.quality import Quality, load_quality
from specdiff.storage.activity import Activity, count_activity
from specdiff.storage.jobs import Queue, count_jobs
from specdiff.storage.model_runs import Usage, list_usage, spent_this_month
from specdiff.storage.reviews import Agreement, count_agreement
from specdiff.storage.sources import list_sources

router = APIRouter()


class Metrics(BaseModel):
    documents: int
    versions: int
    requirements: int  # In the current versions.
    model: ModelInUse | None  # Asked about single changes. None if it is off.
    search_model: ModelInUse | None  # For search by meaning. None if it is off.
    check_model: ModelInUse | None  # Asked about single files. None if it is off.
    monthly_limit_usd: Decimal | None  # For all together. None if nothing can cost money.
    spent_this_month_usd: Decimal
    usage: list[Usage]  # Every model that was ever called.
    agreement: Agreement  # Between a person and the model that checks files.
    activity: Activity  # What people decided.
    jobs: Queue  # What the worker has to do, and did.
    quality: Quality


@router.get("/metrics")
def get_metrics(app: App, tenant_id: Tenant) -> Metrics:
    with app.engine.connect() as connection:
        documents = list_sources(connection, tenant_id)
        usage = list_usage(connection, tenant_id)
        spent = spent_this_month(connection, tenant_id)
        agreement = count_agreement(connection, tenant_id)
        activity = count_activity(connection, tenant_id)
        jobs = count_jobs(connection, tenant_id)
    limits = (
        app.judge and app.judge.limits.monthly_usd,
        app.meaning and app.meaning.monthly_usd,
        app.checker and app.checker.limits.monthly_usd,
    )
    return Metrics(
        documents=len(documents),
        versions=sum(item.version_count for item in documents),
        requirements=sum(x.current.requirement_count for x in documents if x.current),
        model=model_in_use(app.judge),
        search_model=search_model_in_use(app.meaning),
        check_model=model_in_use(app.checker),
        monthly_limit_usd=next((limit for limit in limits if limit is not None), None),
        spent_this_month_usd=spent,
        usage=usage,
        agreement=agreement,
        activity=activity,
        jobs=jobs,
        quality=load_quality(),
    )
