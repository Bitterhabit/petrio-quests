# Petrio Quests

A lightweight, standalone quest and routine companion for the Petrio ecosystem.

## Current app

The original single-page application is preserved in `index.html`. It includes daily quests, difficulty levels, XP and progression, streak bonuses, gold and rewards, quest history, and a customisable voxel hero.

## Current storage

The current version stores quest and avatar state in browser `localStorage`. It is not yet connected to a shared backend, Alfie, or Petrio OS. Browser-local data should not be treated as synchronised or backed up.

## Direction

Keep this project deliberately focused:

1. Preserve the existing game and its progression.
2. Introduce a small shared quest API so Alfie and Petrio OS can work with the same tasks.
3. Let Alfie create straightforward tasks, while asking for approval before introducing larger goals or routine changes.
4. Add only the recurring-task and routine behaviour needed for reliable day-to-day use.
5. Connect Atlas journal references when useful.

Avoid turning Quests into a general-purpose project manager or an overloaded dashboard.

## Development

Open `index.html` in a modern browser to run the current standalone app. No build step is currently required.
