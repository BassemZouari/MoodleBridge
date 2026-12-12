# Getting started

## 1. Install

MoodleBridge needs Python 3.12 or newer on Windows, macOS or Linux.

```console
uv tool install git+https://github.com/bassemzouari/MoodleBridge@v1.2.1
```

With pipx instead of uv:

```console
pipx install git+https://github.com/bassemzouari/MoodleBridge@v1.2.1
```

Check the installation:

```console
moodlebridge --version
```

## 2. Add your Moodle site

Use the address you open in the browser, for example the page you see after
logging in. MoodleBridge strips common page suffixes such as `/login/index.php`
or `/my/`.

```console
moodlebridge site add uni https://moodle.example.org
```

MoodleBridge contacts the site, confirms that it is a Moodle site with the
mobile web service enabled, and shows the login method the site recommends.
`uni` is a local name of your choice. Use `--default` to make it the default
when you configure several sites.

If the site uses a certificate from a private certificate authority (common on
internal or test servers), pass the authority's PEM file with `--ca-file`.

## 3. Sign in

```console
moodlebridge login
```

For browser sign-in, MoodleBridge opens your browser. Sign in as usual, then copy
the address of the **Click here to launch the app** link and paste it into the
hidden prompt. [Authentication](authentication.md) explains each method in detail.

## 4. Look around

```console
moodlebridge doctor              # which features your site offers
moodlebridge courses             # enrolled courses
moodlebridge deadlines           # what is due in the next 14 days
moodlebridge calendar deadlines.ics --days 30  # export a local snapshot
moodlebridge contents ALG        # sections and activities of a course
moodlebridge books ALG           # visible book chapters and IDs
moodlebridge glossaries NET      # list course glossaries
moodlebridge lessons NET         # list lesson metadata
moodlebridge announcements ALG
moodlebridge grades              # overview; add -c ALG for one course
```

You can refer to a course by its ID, its short name (`ALG`) or a unique part of
its full name (`algorithms`).

## 5. Get your files

```console
moodlebridge files ALG                        # list files with their URLs
moodlebridge read <URL>                       # print the text of a PDF, HTML or text file
moodlebridge download <URL> -o ~/Downloads
moodlebridge sync ALG ~/Courses/Algorithms    # mirror all course files
```

Run `sync` again at any time; it downloads only new and changed files.
It never deletes files or overwrites files you changed.

## 6. Connect an AI assistant (optional)

```console
claude mcp add --scope user moodle -- moodlebridge mcp
```

See [MCP server](mcp.md) for other clients.

## Several sites

```console
moodlebridge site add work https://lms.example.org
moodlebridge login --site work
moodlebridge --site work courses
moodlebridge site default work
```

## Uninstall

```console
moodlebridge logout              # for each site: removes the stored token
uv tool uninstall moodlebridge   # or: pipx uninstall moodlebridge
```

The configuration file (see [configuration](cli.md#configuration)) contains no
secrets and can be deleted.
