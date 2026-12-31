import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  GithubIcon,
  Globe02Icon,
  GlobeOffIcon,
} from "@hugeicons/core-free-icons"
import { buttonVariants } from "@/components/ui/button"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"

function siteUrl(value: string | null | undefined) {
  if (typeof value !== "string" || !URL.canParse(value)) return
  const url = new URL(value)
  if (
    !["https:", "http:"].includes(url.protocol) ||
    /^(?:www\.)?github\.com$|(?:^|\.)githubusercontent\.com$/i.test(
      url.hostname
    ) ||
    /\.(?:exe|msi|dmg|apk|zip|tgz|tar\.gz|user\.js)$/i.test(url.pathname) ||
    url.username ||
    url.password
  )
    return
  return url
}

export function RepoLinks({
  repo,
  homepage,
  layout,
}: {
  repo: string
  homepage?: string | null
  layout: "row" | "mobile" | "detail"
}) {
  const site = siteUrl(homepage)
  const unavailable =
    homepage === undefined ? "暂未获取官网地址" : "仓库未提供独立官网"
  const siteName =
    site &&
    /(^|\.)(discord\.gg|discord\.com|t\.me|linkedin\.com|skool\.com)$/.test(
      site.hostname
    )
      ? "社区"
      : site?.hostname === "arxiv.org"
        ? "论文"
        : "官网"
  const compact = layout === "row"
  const full = layout === "detail"
  const links = [
    {
      name: "GitHub",
      icon: GithubIcon,
      href: "https://github.com/" + repo,
      hint: "打开 GitHub 仓库",
    },
    {
      name: siteName,
      icon: site ? Globe02Icon : GlobeOffIcon,
      href: site?.href,
      hint: site ? "访问" + siteName + " · " + site.hostname : unavailable,
    },
  ]
  return (
    <div
      className={"repo-links links-" + layout}
      onClick={(e) => e.stopPropagation()}
    >
      {links.map(({ name, icon, href, hint }) => {
        const style = buttonVariants({
          variant: full ? (name === "GitHub" ? "default" : "outline") : "ghost",
          size: compact ? "icon-sm" : full ? "default" : "xs",
        })
        return (
          <Tooltip key={name}>
            <TooltipTrigger
              aria-label={(href ? name : hint) + " · " + repo}
              render={
                href ? (
                  <a
                    className={style}
                    href={href}
                    target="_blank"
                    rel="noopener noreferrer"
                  />
                ) : (
                  <span
                    className={style}
                    role="link"
                    aria-disabled="true"
                    tabIndex={0}
                  />
                )
              }
            >
              <Icon
                icon={icon}
                data-icon={compact ? undefined : "inline-start"}
              />
              {!compact && (full && !href ? "暂无官网" : name)}
            </TooltipTrigger>
            <TooltipContent>{hint}</TooltipContent>
          </Tooltip>
        )
      })}
    </div>
  )
}
