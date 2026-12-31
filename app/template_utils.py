from fastapi.templating import Jinja2Templates as FastAPIJinja2Templates

from app.flash import pop_flash
from app.formatting import money
from app.timeutils import describe_utc_time
from app.colors import safe_color
from app.links import safe_href
from app.price_age import STALE_PRICE_HOURS, price_is_stale
from app.static_files import static_url
from app import brand


class Jinja2Templates(FastAPIJinja2Templates):
    """Compatibility wrapper for Starlette/FastAPI TemplateResponse changes.

    The app currently uses the older:
        TemplateResponse("template.html", {"request": request, ...})

    Newer Starlette expects:
        TemplateResponse(request, "template.html", {...})

    This wrapper accepts both styles so we can keep router code stable.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Templates link static files with {{ static_url("js/x.js") }} (PERF-7).
        self.env.globals["static_url"] = static_url
        # User-entered links render only when they are http(s) (B-9).
        self.env.filters["safe_href"] = safe_href
        self.env.filters["safe_color"] = safe_color
        # One-time success messages after a reload or redirect (UI-14).
        self.env.globals["pop_flash"] = pop_flash
        # {{ amount|money }} → -$1,234.56 (UI-12).
        self.env.filters["money"] = money
        # Stored naive-UTC times in the household zone, with "x ago" (UI-36).
        self.env.filters["local_time"] = describe_utc_time
        # {% if holding.last_price_updated is stale_price %} (ENG-11).
        self.env.tests["stale_price"] = price_is_stale
        self.env.globals["STALE_PRICE_HOURS"] = STALE_PRICE_HOURS
        # {{ app_name }}: "Lantern", in page titles and the sidebar.
        self.env.globals["app_name"] = brand.APP_NAME

    def TemplateResponse(self, *args, **kwargs):
        if args and isinstance(args[0], str):
            name = args[0]
            context = args[1] if len(args) > 1 else kwargs.pop("context", {})
            request = kwargs.pop("request", None) or context.get("request")
            if request is None:
                raise ValueError("TemplateResponse context must include 'request'")
            return super().TemplateResponse(request, name, context, **kwargs)
        return super().TemplateResponse(*args, **kwargs)
