"""Role sets for ``@studio_endpoint(roles=...)``, spelled as the contract's "who may call" letters (1.1)."""

from jarz_social.services.studio.actor import CREATOR, FOUNDER, LEAD, SERVICE, STORY_LEAD, UPLOADER

F, L, C, S, V, U = FOUNDER, LEAD, CREATOR, STORY_LEAD, SERVICE, UPLOADER

PEOPLE = (F, L, C, S)  # the four people who use the app
PEOPLE_AND_BOT = (F, L, C, S, V)  # plus studio-bot (read endpoints of settings and others)
EVERYONE = (F, L, C, S, V, U)  # session.me
LEAD_UP = (F, L)
FOUNDER_ONLY = (F,)
