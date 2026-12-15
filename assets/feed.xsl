<?xml version="1.0" encoding="UTF-8"?>
<!-- Makes the RSS feeds readable when opened in a browser. Feed readers ignore it. -->
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform" xmlns:atom="http://www.w3.org/2005/Atom">
  <xsl:output method="html" encoding="UTF-8" indent="yes"/>
  <xsl:template match="/rss/channel">
    <html lang="{language}">
      <head>
        <meta charset="UTF-8"/>
        <meta name="viewport" content="width=device-width, initial-scale=1"/>
        <meta name="robots" content="noindex"/>
        <title><xsl:value-of select="title"/> · RSS</title>
        <link rel="icon" href="/assets/favicon.png"/>
        <style>
          body{margin:0;background:#fff;color:#1a1a1a;font:16px/1.5 Georgia,"Times New Roman",serif}
          header{background:#00142f;color:#fff;padding:28px 20px}
          .wrap{max-width:760px;margin:0 auto}
          header h1{margin:0 0 6px;font-size:26px}
          header p{margin:0;color:#d9dde4;font-family:system-ui,sans-serif;font-size:14px}
          .how{border-left:4px solid #b7843f;background:#faf6ef;padding:14px 16px;margin:24px 0;font-family:system-ui,sans-serif;font-size:14px}
          .how code{background:#fff;border:1px solid #e3d7c3;padding:2px 6px;word-break:break-all}
          a{color:#00142f}
          ol{list-style:none;padding:0;margin:0 0 40px}
          li{border-bottom:1px solid #e6e6e6;padding:14px 0}
          li a{font-size:18px;font-weight:bold;text-decoration:none}
          li a:hover{text-decoration:underline;color:#b7843f}
          .meta{font-family:system-ui,sans-serif;font-size:13px;color:#666;margin-top:4px}
          .gold{color:#b7843f;font-weight:600}
        </style>
      </head>
      <body>
        <header><div class="wrap">
          <h1><xsl:value-of select="title"/></h1>
          <p><xsl:value-of select="description"/></p>
        </div></header>
        <main class="wrap" style="padding:0 20px">
          <div class="how">
            <span class="gold">RSS feed.</span> Copy this address into your feed reader to follow new articles and news:
            <br/><code><xsl:value-of select="atom:link[@rel='self']/@href"/></code>
            <br/><a href="{link}">← Back to the site</a>
          </div>
          <ol>
            <xsl:for-each select="item">
              <li>
                <a href="{link}"><xsl:value-of select="title"/></a>
                <div class="meta"><xsl:value-of select="substring(pubDate,1,22)"/> · <xsl:value-of select="description"/></div>
              </li>
            </xsl:for-each>
          </ol>
        </main>
      </body>
    </html>
  </xsl:template>
</xsl:stylesheet>
