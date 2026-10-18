from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from api.routers.admin import require_admin
from core_ai.business_config import BusinessConfigError, validate_business_id
from scheduling.google_calendar_provider import GoogleCalendarProvider

router = APIRouter(
    prefix="/oauth/google",
    tags=["Calendar OAuth"],
)

provider = GoogleCalendarProvider()


def _checked_business_id(business_id: str) -> str:
    try:
        return validate_business_id(business_id)
    except BusinessConfigError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


# Admin-only: whoever completes this flow decides which Google account a
# business's bookings and emails go through. Left open, anyone could attach
# their own account to any business. The callback stays open because Google
# redirects the browser to it, and the PKCE verifier saved here is what stops
# a forged callback from completing.
@router.get("/connect", dependencies=[Depends(require_admin)])
def connect(business_id: str):
    auth_url = provider.get_authorization_url(_checked_business_id(business_id))
    return RedirectResponse(auth_url)


@router.get("/callback")
def callback(request: Request):
    # business_id was encoded into the OAuth `state` param by
    # get_authorization_url() above -- this is how the callback (a
    # separate request, with no other context) knows which business
    # this authorization belongs to.
    business_id = request.query_params.get("state")
    if not business_id:
        raise HTTPException(
            status_code=400,
            detail="Missing state (business_id) in Google's OAuth callback.",
        )

    try:
        provider.handle_oauth_callback(_checked_business_id(business_id), str(request.url))
    except RuntimeError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    return HTMLResponse(
        "<html><body><h3>Google Calendar connected successfully.</h3>"
        "<p>You can close this tab.</p></body></html>"
    )
