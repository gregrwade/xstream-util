- move successful downloads cache files into a media library metadata folder
    - one to one relationship between a downloaded file and the meta data cache file
    - get extra meta data such as fan art, etc, and save with the cache file
- add media library methods
    - list all movies
    - list all shows
    - list all seasons for a show
    - list all episodes for a show and season
    - sanity check between media files and metadata files
        - if a file vanishes, skip loading the metadata and log an error only
        - if a metadata file vanishes, log an error




- integrate into git. find out the best antigravity way to do that.
- add a command line option to create download script for a show in one step, not two (search/etc)
- add a per-season filter for the the download script command, and website
- api interface using flask alternative for apis
- new client using the api
- mcp server to connect to the api
- dockerised version hosted on nas from git
- goal to have a few monitored directories detecting new episodes automatically
- ability to favourite show seasons
- handle downloading in the application and handle sync of shows
- track which episodes we have safely downloaded in our library
- have all operations take place from AI agents via a web app using MCP
- add operations to fetch our downloaded shows - all the same operations we exposed command line before, but flagged for our internally downloaded only?
- have ai recommend similar shows

 
