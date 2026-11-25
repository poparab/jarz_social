"""Role sets for ``@studio_endpoint(roles=...)``, spelled as the contract's "who may call" letters (1.1)."""

from jarz_social.services.studio.actor import CREATOR, FOUNDER, LEAD, SERVICE, STORY_LEAD, UPLOADER

F, L, C, S, V, U = FOUNDER, LEAD, CREATOR, STORY_LEAD, SERVICE, UPLOADER

PEOPLE = (F, L, C, S)  # the four people who use the app
PEOPLE_AND_BOT = (F, L, C, S, V)  # plus studio-bot (read endpoints of settings and others)
EVERYONE = (F, L, C, S, V, U)  # session.me
LEAD_UP = (F, L)
FOUNDER_ONLY = (F,)

# Contract v1.1: the script user (V, studio-bot) may call every READ endpoint except the personal ones (my Today, my
# Inbox, my notifications, my notification settings, my hand-post list). ``studio_endpoint`` adds V to the roles of any
# call that is not ``write=True`` and not ``personal=True``, so a role set above never needs to list V for a read, and a
# write never gets V from here: a person's write (approve, fix, rate, comment, answer, move, ad state...) refuses V.
