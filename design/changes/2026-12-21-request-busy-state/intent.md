# Intent: the request page must not show an old state while PRISM works on it

## Problem
An engineer pressed "Send 4 queued changes to Build", went to another page while the rebuild ran, and came back. The
request page showed the state from before the rebuild with every button on. Pressing Send again failed with
"The note is empty".

## Cause
The page keeps "working" only in the browser. Opened again, it reads the request from disk, which still holds the
state from before the rebuild until the rebuild saves. The second Send waited for the rebuild, found nothing queued
and an empty note, and was refused. Other buttons could have acted on a result nobody had seen.

## Outcome wanted
- The page, opened again or in another tab, shows that PRISM is still working, keeps the buttons off and shows the
  new state when the work ends.
- A second action on the same request is refused at once with a reason a person understands.
