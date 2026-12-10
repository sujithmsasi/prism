# Intent: pages answer quickly after sign-in, also while a run is going

- Date: 2026-12-10
- Owner: data engineer using PRISM on a Windows laptop
- Status: approved 2026-12-10
- Ticket: none

## Problem
Right after sign-in the domain list took 3.3 s, the sidebar 6.8 s and the all-domains page 36 s on a Windows laptop with about
20 objects. Object pages took 2 to 17 s, and the engines list up to 18 s. The same pages take tens of milliseconds on Linux
with a copy of the same warehouse. Timed on the laptop in-process, each page alone takes 0.3 to 0.7 s (6 s for the first
all-domains page, 4.3 s of it loading the table libraries); in the server the requests that a page fires at once
(about 8 for an object page) wait on each other. Every request parses every spec and every draft file again, opens each
table to count rows, page counts hold the run lock that a Run now keeps for the whole run, and the engines list starts
`java -version` on each call.

## Outcome
Pages that list objects read each unchanged spec and draft once, count rows without waiting for a run and without
creating or changing tables, the engines list does not start Java again, and the table libraries load when the server
starts instead of inside the first page.

## Result checked on one real case
A copy of the laptop's warehouse (20 objects, 3 Salesforce): warm portfolio 61 ms -> under 10 ms, system page 71 ms ->
13 ms, sidebar 22 ms -> 8 ms on Linux; a system page loads while another thread holds the run lock.

## Constraints
- D108 (count cache by table version), D72 (a broken object must not fail a page); tests-and-verify; company-free.

## Not in this intent
- Spark engine counts (one shared session; they still go through the run lock).
- Antivirus or memory settings on the laptop.

## Open questions
- none
