"""HTTP routes, in one module for each subject.

`admit` decides about every request to `router`. Without sign-in, every request acts as one local
user, so `specdiff.main` adds these routes only when the environment is `local`.
Two modules are apart: `webhooks`, where GitHub proves with a signature who it is, and
`signing_in`, which must work for people who are not signed in.
"""

from fastapi import APIRouter, Depends

from specdiff.api import affected, comparisons, documents, issues, metrics, people, repositories
from specdiff.api.access import admit

router = APIRouter(prefix="/api", dependencies=[Depends(admit)])
router.include_router(documents.router)
router.include_router(comparisons.router)
router.include_router(repositories.router)
router.include_router(affected.router)
router.include_router(issues.router)
router.include_router(metrics.router)
router.include_router(people.router)
