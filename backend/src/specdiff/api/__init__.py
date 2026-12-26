"""HTTP routes, in one module for each subject.

There is no sign-in yet: every request acts as one local user. `specdiff.main` therefore adds these
routes only when the environment is `local`, and `require_local_page` keeps other websites out.
"""

from fastapi import APIRouter, Depends

from specdiff.api import affected, comparisons, documents, metrics
from specdiff.api.access import require_local_page

router = APIRouter(prefix="/api", dependencies=[Depends(require_local_page)])
router.include_router(documents.router)
router.include_router(comparisons.router)
router.include_router(affected.router)
router.include_router(metrics.router)
