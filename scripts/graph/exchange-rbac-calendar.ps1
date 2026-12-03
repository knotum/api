<#
.SYNOPSIS
    Grants the knotum API's Entra app read access to the calendar of exactly one Exchange Online mailbox
    through RBAC for Applications, and checks the result. With -Group it grants the three roles of the
    calendar arc on the direct members of one mail-enabled security group instead.

.DESCRIPTION
    Idempotent: every object is looked up first and reused if it exists and matches this setup;
    an object with the same name that does not match stops the script.

      1. Service principal pointer in Exchange for the Entra app (New-ServicePrincipal).
      2. Management scope whose filter matches exactly one mailbox, by its ExternalDirectoryObjectId
         (the Entra object ID of the mailbox user: unique and stable, unlike an address, which the
         filterable-properties doc says also matches proxy addresses). If Exchange rejects that
         filter, -FilterProperty EmailAddresses scopes by the mailbox's primary SMTP address instead.
         A reused scope must carry exactly this filter.
      3. Role assignment "Application Calendars.Read" for the app, restricted to that scope. A reused
         assignment must be assigned to this app's service principal and use this scope.
      4. Test-ServicePrincipalAuthorization: the in-scope mailbox must be InScope True; the
         out-of-scope mailbox must show at least one "Application Calendars.Read" row, all InScope False.

    Output names only role, scope and True/False - no IDs, tenant data or addresses - so it can be
    pasted into an agent chat. Error messages from Exchange cmdlets may still contain IDs.
    Exit code 0 when the checks hold (or under -WhatIf, when steps would still run first), 1 otherwise:
    a declined step, an object that stays invisible after creation, or a failed check.

    PREREQUISITES
      - PowerShell 7 and the ExchangeOnlineManagement module 3.x or later.
      - Connect-ExchangeOnline run by the maintainer in the same session before this script, as an
        Exchange Administrator (or Organization Management member). The script never signs in itself.
      - The Entra app registration "knotum-api" and its Enterprise application (service principal).
        -AppId is the Application (client) ID, -ServicePrincipalObjectId the Object ID shown on the
        ENTERPRISE APPLICATION's overview - not the Object ID on the App registration page.

    WARNING - NEVER GRANT Calendars.* OR Mail.* APPLICATION PERMISSIONS IN ENTRA
      Entra grants and Exchange RBAC grants are a union. An application permission such as
      Calendars.Read consented in Entra ("API permissions") opens every mailbox in the tenant and
      voids this scope. The app needs no Graph application permission in Entra at all. This script
      cannot see Entra grants, and Test-ServicePrincipalAuthorization ignores them.

    PROPAGATION
      New objects can take a moment to become visible. The lookup retries cover only the checks
      (and the removal checks): an error of any Exchange call stops the run (each passes
      -ErrorAction Stop); a rerun fixes a replication error, since the script reuses what exists.
      Test-ServicePrincipalAuthorization bypasses the permission cache, so it passes at once. Real
      Graph calls see a change only after the cache resets: 30 minutes for an idle app, up to 2 hours
      for an active one.

    UNDO
      Run with -Remove (-Mailbox optional; with it, the scope's filter must name that mailbox). It
      first checks that the role assignment and the scope are the ones this setup creates, then
      removes both and fails if either is still there. The service principal pointer stays: it grants nothing on its own, and other
      knotum API features may hold role assignments through it. Remove it by hand with
      Remove-ServicePrincipal once no role assignment uses it.

    RENAMING
      Exchange refuses a second management scope with the same filter, so a new -ScopeName for the
      same mailbox cannot be set up next to the old one. Rename the scope in place
      (Set-ManagementScope -Identity <old> -Name <new>; its role assignment follows the object),
      run this script with the new -ScopeName to add "<new>-calendars-read", then remove the old
      assignment with Remove-ManagementRoleAssignment. Rename the pointer with
      Set-ServicePrincipal -Identity <sp-object-id> -DisplayName <name>; this script reuses an
      existing pointer by AppId and never renames it. On 2026-12-02 "skillforge-calendar-lessons"
      became "knotum-calendar-lessons" and the pointer "skillforge" became "knotum-api" this way.

    GROUP MODE (-Group; docs/specs/calendar-categories.md, ADR 0011 point 5)
      The lesson mailboxes are the direct members of one mail-enabled security group, which the
      maintainer creates and fills; the script only reads the group and stops if it is missing or of
      another type. It reuses or creates, each checked like the objects above:
        1. the service principal pointer (as above);
        2. the management scope knotum-lesson-mailboxes with the filter
           MemberOfGroup -eq '<distinguished name of the group>' (nested members are out of scope);
        3. one role assignment per role, each restricted to that scope:
             Application Calendars.Read            knotum-lesson-mailboxes-calendars-read
             Application Calendars.ReadWrite       knotum-lesson-mailboxes-calendars-readwrite
             Application MailboxSettings.ReadWrite knotum-lesson-mailboxes-mailboxsettings-readwrite
      A second run changes nothing and says so. -MemberMailbox must be a direct member of the group and
      -OutOfScopeMailbox must not be one; Test-ServicePrincipalAuthorization must show each role InScope
      True for the member through the group scope and InScope False for the outsider. The single-mailbox
      setup (-ScopeName) is neither changed nor removed by -Group; while both exist, its Calendars.Read row
      is reported as a note, and each setup accepts the other's scope in its checks. A run stops before any
      change when another role assignment uses the group scope. -Remove -Group removes exactly the three
      assignments and the group scope and keeps the group, the pointer and the single-mailbox setup; it also
      works after the group was deleted, as long as the scope's filter still has the shape this script writes.
      An Exchange error text may hold the group's distinguished name: trim it before pasting the output.

      Create the group and add a lesson mailbox first, in the same Exchange Online session:
        New-DistributionGroup -Name 'knotum lesson mailboxes' -Alias knotum-lesson-mailboxes -Type Security
        Set-DistributionGroup -Identity knotum-lesson-mailboxes -HiddenFromAddressListsEnabled $true  # optional
        Add-DistributionGroupMember -Identity knotum-lesson-mailboxes -Member <lesson-mailbox>

.PARAMETER AppId
    Application (client) ID of the Entra app.
.PARAMETER ServicePrincipalObjectId
    Object ID of the Enterprise application (service principal) - not of the App registration.
.PARAMETER Mailbox
    The one mailbox whose calendar the app may read (any identity Get-Mailbox accepts).
.PARAMETER OutOfScopeMailbox
    A second mailbox for the negative check; it must come back InScope False.
.PARAMETER ScopeName
    Name of the management scope; the role assignment is named "<ScopeName>-calendars-read".
.PARAMETER DisplayName
    Display name of the service principal pointer in Exchange.
.PARAMETER FilterProperty
    Recipient property the scope filters on: ExternalDirectoryObjectId (default) or EmailAddresses.
.PARAMETER Remove
    Tear down the role assignment and the scope this script creates instead of creating them; with -Group,
    the three group assignments and the group scope.
.PARAMETER Group
    The mail-enabled security group whose direct members are the lesson mailboxes (any identity
    Get-DistributionGroup accepts). Selects the group mode.
.PARAMETER MemberMailbox
    A direct member of -Group for the positive check; every role must come back InScope True for it.

.EXAMPLE
    Connect-ExchangeOnline -UserPrincipalName <admin-upn>
    ./scripts/graph/exchange-rbac-calendar.ps1 -AppId <app-id> -ServicePrincipalObjectId <sp-object-id> `
        -Mailbox <calendar-mailbox> -OutOfScopeMailbox <other-mailbox> -WhatIf

.EXAMPLE
    ./scripts/graph/exchange-rbac-calendar.ps1 -AppId <app-id> -ServicePrincipalObjectId <sp-object-id> -Remove -WhatIf

.EXAMPLE
    ./scripts/graph/exchange-rbac-calendar.ps1 -AppId <app-id> -ServicePrincipalObjectId <sp-object-id> `
        -Group knotum-lesson-mailboxes -MemberMailbox <lesson-mailbox> -OutOfScopeMailbox <other-mailbox>

.EXAMPLE
    ./scripts/graph/exchange-rbac-calendar.ps1 -AppId <app-id> -ServicePrincipalObjectId <sp-object-id> `
        -Remove -Group knotum-lesson-mailboxes -WhatIf

.LINK
    https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac
#>
#Requires -Version 7.0
[CmdletBinding(SupportsShouldProcess, DefaultParameterSetName = 'Setup')]
param(
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][guid] $AppId,
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][guid] $ServicePrincipalObjectId,
    [Parameter(Mandatory, ParameterSetName = 'Setup')]
    [Parameter(ParameterSetName = 'Remove')]
    [ValidateNotNullOrEmpty()][string] $Mailbox,
    [Parameter(Mandatory, ParameterSetName = 'Setup')]
    [Parameter(Mandatory, ParameterSetName = 'Group')]
    [ValidateNotNullOrEmpty()][string] $OutOfScopeMailbox,
    [Parameter(Mandatory, ParameterSetName = 'Group')]
    [Parameter(Mandatory, ParameterSetName = 'RemoveGroup')]
    [ValidateNotNullOrEmpty()][string] $Group,
    [Parameter(Mandatory, ParameterSetName = 'Group')][ValidateNotNullOrEmpty()][string] $MemberMailbox,
    [ValidateLength(1, 47)][ValidatePattern('^[A-Za-z0-9-]+$')][string] $ScopeName = 'knotum-calendar-lessons',
    [ValidateNotNullOrEmpty()][string] $DisplayName = 'knotum-api',
    [ValidateSet('ExternalDirectoryObjectId', 'EmailAddresses')][string] $FilterProperty = 'ExternalDirectoryObjectId',
    [Parameter(Mandatory, ParameterSetName = 'Remove')]
    [Parameter(Mandatory, ParameterSetName = 'RemoveGroup')]
    [switch] $Remove
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# The Exchange cmdlets are functions of a generated module and run in its session state, which this preference
# does not reach: their errors stay non-terminating. Every Exchange call therefore passes -ErrorAction Stop, so a
# failed write never reads as done and a failed read never as "not present".

$RoleName = 'Application Calendars.Read'
$AssignmentName = "$ScopeName-calendars-read"
$LookupAttempts = 6
$LookupDelaySeconds = 10
$appIdText = $AppId.ToString()
# Group mode (ADR 0011 point 5): one scope over the group's direct members, one assignment per role.
$GroupScopeName = 'knotum-lesson-mailboxes'
$GroupAssignments = [ordered]@{
    'Application Calendars.Read'            = "$GroupScopeName-calendars-read"
    'Application Calendars.ReadWrite'       = "$GroupScopeName-calendars-readwrite"
    'Application MailboxSettings.ReadWrite' = "$GroupScopeName-mailboxsettings-readwrite"
}
$spObjectIdText = $ServicePrincipalObjectId.ToString()

function Fail([string] $Message) {
    Write-Host "FAIL: $Message" -ForegroundColor Red
    exit 1
}

# --- Preconditions -------------------------------------------------------------------------------

$module = Get-Module -Name ExchangeOnlineManagement
if (-not $module) {
    $module = Get-Module -ListAvailable -Name ExchangeOnlineManagement | Sort-Object Version -Descending | Select-Object -First 1
}
if (-not $module -or $module.Version.Major -lt 3) {
    Fail 'ExchangeOnlineManagement 3.x or later is required (Install-Module ExchangeOnlineManagement).'
}
if (-not (Get-Command Get-ConnectionInformation -ErrorAction SilentlyContinue) -or
    -not (Get-ConnectionInformation -ErrorAction Stop | Where-Object { $_.State -eq 'Connected' })) {
    Fail 'Not connected. Run Connect-ExchangeOnline first, then this script in the same session.'
}

# Exact lookups only: a non-existent -Identity makes some Get-* cmdlets return every object.
function Find-ServicePrincipal { Get-ServicePrincipal -ErrorAction Stop | Where-Object { $_.AppId -eq $appIdText } }
function Find-NamedScope([string] $Name) { Get-ManagementScope -ErrorAction Stop | Where-Object { $_.Name -eq $Name } }
function Find-Scope { Find-NamedScope $ScopeName }
function Find-RoleAssignment([string] $Role, [string] $Name) {
    Get-ManagementRoleAssignment -Role $Role -ErrorAction Stop | Where-Object { $_.Name -eq $Name }
}
function Find-Assignment { Find-RoleAssignment $RoleName $AssignmentName }

function Invoke-ReadOnly([scriptblock] $Command) {
    # Test-ServicePrincipalAuthorization only reads; keep -WhatIf and -Confirm from leaking into it.
    $WhatIfPreference = $false
    $ConfirmPreference = 'None'
    & $Command
}

function Get-OptionalProperty($Object, [string] $Name) {
    # StrictMode throws on a missing property; an assignment may lack one of the assignee fields.
    $property = $Object.PSObject.Properties[$Name]
    if ($property) { "$($property.Value)" }
}

function Get-CalendarRows([string] $Resource) {
    Invoke-ReadOnly { Test-ServicePrincipalAuthorization -Identity $spObjectIdText -Resource $Resource -ErrorAction Stop } |
        Where-Object { $_.RoleName -eq $RoleName }
}

function Format-Row($Row) {
    $known = $Row.AllowedResourceScope -in @($ScopeName, $GroupScopeName)
    $scope = if ($known) { $Row.AllowedResourceScope } else { "<other $($Row.ScopeType)>" }
    "$($Row.RoleName) | $scope | InScope $($Row.InScope)"
}

function Format-Filter([string] $Property, [string] $Value) {
    "$Property -eq '$($Value -replace "'", "''")'"
}

function ConvertTo-NormalFilter([string] $Filter) {
    # Whitespace and outer parentheses are all Exchange may add; case is ignored by -eq.
    $text = ($Filter -replace '\s+', ' ').Trim()
    while ($text -match '^\((.*)\)$') { $text = $Matches[1].Trim() }
    $text
}

function Test-OwnScope($Scope) {
    # With a mailbox: exactly the filter this script writes. Without (-Remove): one clause of that shape.
    $actual = ConvertTo-NormalFilter $Scope.RecipientFilter
    if ($expectedFilter) { return $actual -eq $expectedFilter }
    $actual -match "^(ExternalDirectoryObjectId|EmailAddresses) -eq '([^']|'')*'$"
}

function Test-OwnRoleAssignment($Assignment, [string] $Role, [string] $Scope) {
    # The named assignment must be assigned to this service principal and use this scope, and this app must
    # hold the role through this scope.
    if (-not $servicePrincipal -or "$($Assignment.CustomResourceScope)" -ne $Scope) { return $false }
    if ((Get-OptionalProperty $Assignment 'RoleAssigneeType') -ne 'ServicePrincipal') { return $false }
    $assignees = @('RoleAssignee', 'RoleAssigneeName' | ForEach-Object { Get-OptionalProperty $Assignment $_ })
    if ($assignees -notcontains $spObjectIdText) { return $false }
    $rows = @(Invoke-ReadOnly { Test-ServicePrincipalAuthorization -Identity $spObjectIdText -ErrorAction Stop })
    [bool] ($rows | Where-Object { $_.RoleName -eq $Role -and $_.AllowedResourceScope -eq $Scope })
}

function Test-OwnAssignment($Assignment) { Test-OwnRoleAssignment $Assignment $RoleName $ScopeName }

function Wait-Until([string] $Waiting, [string] $Failure, [scriptblock] $Condition) {
    # A change can take a moment to replicate; look again a few times before giving up.
    for ($attempt = 1; $attempt -le $LookupAttempts; $attempt++) {
        if (& $Condition) { return }
        if ($attempt -lt $LookupAttempts) {
            Write-Host "$Waiting; looking again in $LookupDelaySeconds s ($attempt/$($LookupAttempts - 1))."
            Start-Sleep -Seconds $LookupDelaySeconds
        }
    }
    Fail $Failure
}

function Wait-Visible([string] $What, [scriptblock] $Lookup) {
    Wait-Until "$What not visible yet" "$What is still not visible. Run the script again in a few minutes; it reuses what exists." { [bool] (& $Lookup) }
}

function Wait-Gone([string] $What, [scriptblock] $Lookup) {
    Wait-Until "$What still there" "$What is still there after its removal; remove it by hand." { -not (& $Lookup) }
}

$servicePrincipal = Find-ServicePrincipal
if ($servicePrincipal -and $servicePrincipal.ObjectId -ne $spObjectIdText) {
    Fail 'An Exchange service principal for this AppId exists with a different ObjectId. Check that -ServicePrincipalObjectId is the Enterprise application Object ID.'
}

# --- Group mode (-Group) -------------------------------------------------------------------------
# Neither reads nor changes the single-mailbox scope and assignment, and ends the run with its own exit.

if ($Group) {
    if ($PSBoundParameters.ContainsKey('FilterProperty')) { Fail '-FilterProperty belongs to the single-mailbox setup, not to -Group.' }

    # Exact lookup: a value that matches nothing must not read as "every group". Only "not found" is no group;
    # ambiguity and a lost connection stop the run. The error's text may hold the group's DN: only its kind is shown.
    try {
        $groups = @(Get-DistributionGroup -Identity $Group -ErrorAction Stop)
    } catch {
        $record = $_
        $kind = "$($record.FullyQualifiedErrorId) $($record.CategoryInfo.Reason) $($record.Exception.GetType().FullName)"
        if ($kind -match 'ManagementObjectAmbiguous') {
            Fail '-Group matches more than one recipient; name the group by its primary SMTP address or object ID.'
        }
        if ($kind -notmatch 'ManagementObjectNotFound') {
            Fail "Looking up the group failed ($($record.Exception.GetType().Name)); nothing changed. Check the connection and run again."
        }
        $groups = @()
    }
    if ($groups.Count -gt 1) { Fail "-Group matches $($groups.Count) groups, expected exactly 1." }

    $groupFilter = $null
    if ($groups.Count -eq 1) {
        if ("$($groups[0].RecipientTypeDetails)" -ne 'MailUniversalSecurityGroup') {
            Fail 'The group is no mail-enabled security group; create one with New-DistributionGroup -Type Security.'
        }
        $groupDn = [string] $groups[0].DistinguishedName
        if (-not $groupDn) { Fail 'The group has no DistinguishedName; it cannot be scoped this way.' }
        $groupFilter = Format-Filter 'MemberOfGroup' $groupDn
    } elseif (-not $Remove) {
        Fail 'The group was not found. Create it first with New-DistributionGroup -Type Security (see the DESCRIPTION).'
    }

    function Find-GroupScope { Find-NamedScope $GroupScopeName }
    function Test-GroupScope($Scope) {
        # With the group: exactly the filter this script writes. Without (-Remove, the group already deleted): one
        # clause of that shape.
        $actual = ConvertTo-NormalFilter $Scope.RecipientFilter
        if ($groupFilter) { return $actual -eq (ConvertTo-NormalFilter $groupFilter) }
        $actual -match "^MemberOfGroup -eq '([^']|'')*'$"
    }

    # Check what exists before changing anything: a same-named object that is not this setup's stops the run.
    $scope = Find-GroupScope
    if ($scope -and -not (Test-GroupScope $scope)) {
        if ($Remove) {
            Fail "Management scope $GroupScopeName has a filter this setup does not write$(if ($groupFilter) { ' for this group' }). Nothing removed; check it by hand."
        }
        Fail "Management scope $GroupScopeName exists with a filter that does not name this group. Nothing changed; check it by hand."
    }
    # Only this setup's three assignments may use the scope: anything else would lose its scope, or keep a grant.
    $others = @(Get-ManagementRoleAssignment -ErrorAction Stop | Where-Object {
            "$($_.CustomResourceScope)" -eq $GroupScopeName -and $_.Name -notin @($GroupAssignments.Values)
        })
    if ($others) {
        Fail "$($others.Count) other role assignment(s) use $GroupScopeName. Nothing changed; list them with Get-ManagementRoleAssignment | Where-Object CustomResourceScope -eq '$GroupScopeName' and check them by hand."
    }
    $found = [ordered]@{}
    foreach ($role in $GroupAssignments.Keys) {
        $name = $GroupAssignments[$role]
        $assignment = Find-RoleAssignment $role $name
        if ($assignment -and -not (Test-OwnRoleAssignment $assignment $role $GroupScopeName)) {
            Fail "Role assignment $name exists but does not give this app $role on $GroupScopeName. Nothing changed; check it by hand."
        }
        $found[$role] = $assignment
    }

    $declined = 0  # ShouldProcess said no: -WhatIf, or a step declined at -Confirm

    if ($Remove) {
        foreach ($role in $GroupAssignments.Keys) {
            $name = $GroupAssignments[$role]
            if (-not $found[$role]) {
                Write-Host "Role assignment ${name}: not present."
            } elseif ($PSCmdlet.ShouldProcess("role assignment $name", 'Remove')) {
                # Confirmed above; Exchange's own prompt would let a "No" leave the grant behind a "removed".
                $found[$role] | Remove-ManagementRoleAssignment -Confirm:$false -ErrorAction Stop
                Wait-Gone "Role assignment $name" { Find-RoleAssignment $role $name }
                Write-Host "Role assignment $name removed."
            } else { $declined++ }
        }
        if (-not $scope) {
            Write-Host "Management scope ${GroupScopeName}: not present."
        } elseif ($declined -and -not $WhatIfPreference) {
            Write-Host "Management scope $GroupScopeName kept: a role assignment still uses it."
        } elseif ($PSCmdlet.ShouldProcess("management scope $GroupScopeName", 'Remove')) {
            $scope | Remove-ManagementScope -Confirm:$false -ErrorAction Stop
            Wait-Gone "Management scope $GroupScopeName" { Find-GroupScope }
            Write-Host "Management scope $GroupScopeName removed."
        } else { $declined++ }

        Write-Host "Kept: the group and its members, the service principal pointer and the single-mailbox setup ($ScopeName)."
        if ($declined -and -not $WhatIfPreference) { Fail "$declined step(s) declined; not everything was removed." }
        Write-Host 'Done. Graph calls may keep working until the cache resets (30 minutes to 2 hours).'
        exit 0
    }

    $member = Get-Mailbox -Identity $MemberMailbox -ErrorAction Stop
    $other = Get-Mailbox -Identity $OutOfScopeMailbox -ErrorAction Stop
    if ($other.ExternalDirectoryObjectId -eq $member.ExternalDirectoryObjectId) { Fail '-OutOfScopeMailbox is the same mailbox as -MemberMailbox.' }
    # Only direct members are in scope. Compare by object ID, and by distinguished name where a member lacks one.
    $memberKeys = @(Get-DistributionGroupMember -Identity $groupDn -ResultSize Unlimited -ErrorAction Stop | ForEach-Object {
            Get-OptionalProperty $_ 'ExternalDirectoryObjectId'
            Get-OptionalProperty $_ 'DistinguishedName'
        } | Where-Object { $_ })
    function Test-DirectMember($Candidate) {
        ($memberKeys -contains [string] $Candidate.ExternalDirectoryObjectId) -or ($memberKeys -contains [string] $Candidate.DistinguishedName)
    }
    if (-not (Test-DirectMember $member)) {
        Fail '-MemberMailbox is no direct member of the group. Add it: Add-DistributionGroupMember -Identity <group> -Member <mailbox>.'
    }
    if (Test-DirectMember $other) { Fail '-OutOfScopeMailbox is a member of the group; name a mailbox outside it.' }

    $created = 0

    # 1. Service principal pointer
    if ($servicePrincipal) {
        Write-Host 'Service principal pointer: exists, reused.'
    } elseif ($PSCmdlet.ShouldProcess("service principal pointer $DisplayName", 'Create')) {
        $servicePrincipal = New-ServicePrincipal -AppId $appIdText -ObjectId $spObjectIdText -DisplayName $DisplayName -ErrorAction Stop
        Write-Host 'Service principal pointer: created.'
        $created++
    } else { $declined++ }

    # 2. Management scope over the group's direct members
    $scopeReady = [bool] $scope
    if ($scope) {
        Write-Host "Management scope ${GroupScopeName}: exists, reused."
    } elseif ($PSCmdlet.ShouldProcess("management scope $GroupScopeName", 'Create')) {
        $null = New-ManagementScope -Name $GroupScopeName -RecipientRestrictionFilter $groupFilter -ErrorAction Stop
        Write-Host "Management scope ${GroupScopeName}: created."
        $scopeReady = $true
        $created++
    } else { $declined++ }

    # 3. One role assignment per role, restricted to the scope. Without the pointer or the scope an assignment
    # cannot be made: a declined step skips them instead of letting Exchange fail half-way.
    $missing = if (-not $servicePrincipal) { 'the service principal pointer' } elseif (-not $scopeReady) { "management scope $GroupScopeName" }
    foreach ($role in $GroupAssignments.Keys) {
        $name = $GroupAssignments[$role]
        if ($found[$role]) {
            Write-Host "Role assignment ${name}: exists, reused."
        } elseif ($missing -and -not $WhatIfPreference) {
            Write-Host "Role assignment ${name}: skipped, $missing was not created."
            $declined++
        } elseif ($PSCmdlet.ShouldProcess("role assignment $name ($role on $GroupScopeName)", 'Create')) {
            $null = New-ManagementRoleAssignment -Name $name -Role $role -App $spObjectIdText -CustomResourceScope $GroupScopeName -ErrorAction Stop
            Write-Host "Role assignment ${name}: created."
            $created++
        } else { $declined++ }
    }

    if ($declined) {
        if ($WhatIfPreference) {
            Write-Host "Checks skipped (-WhatIf): $declined step(s) would run first."
            exit 0
        }
        Fail "$declined step(s) declined; nothing was checked. Run again and confirm every step."
    }
    if (-not $created) { Write-Host 'Nothing changed: every object existed and was reused.' }

    # 4. Checks (bypass the permission cache)
    Wait-Visible 'The service principal pointer' { Find-ServicePrincipal }
    Wait-Visible "Management scope $GroupScopeName" { Find-GroupScope }
    foreach ($role in $GroupAssignments.Keys) {
        $name = $GroupAssignments[$role]
        Wait-Visible "Role assignment $name" { Find-RoleAssignment $role $name }
    }

    $ok = $true
    Write-Host '--- Test-ServicePrincipalAuthorization ---'
    $memberRows = @(Invoke-ReadOnly { Test-ServicePrincipalAuthorization -Identity $spObjectIdText -Resource $member.DistinguishedName -ErrorAction Stop })
    $otherRows = @(Invoke-ReadOnly { Test-ServicePrincipalAuthorization -Identity $spObjectIdText -Resource $other.DistinguishedName -ErrorAction Stop })
    foreach ($role in $GroupAssignments.Keys) {
        $inRows = @($memberRows | Where-Object { $_.RoleName -eq $role })
        $inRows | ForEach-Object { Write-Host ("member mailbox:       " + (Format-Row $_)) }
        if (-not ($inRows | Where-Object { $_.AllowedResourceScope -eq $GroupScopeName -and "$($_.InScope)" -eq 'True' })) {
            $ok = $false; Write-Host "FAIL: $role is not InScope True for the member mailbox via $GroupScopeName." -ForegroundColor Red
        }
        # The single-mailbox setup may still grant Calendars.Read through its own scope; any other scope is too wide.
        $foreign = @($inRows | Where-Object {
                $_.AllowedResourceScope -ne $GroupScopeName -and -not (
                    $role -eq $RoleName -and $_.AllowedResourceScope -eq $ScopeName -and "$($_.ScopeType)" -eq 'CustomRecipientScope')
            })
        if ($foreign) { $ok = $false; Write-Host "FAIL: the app holds $role through another scope as well; remove it." -ForegroundColor Red }

        $outRows = @($otherRows | Where-Object { $_.RoleName -eq $role })
        $outRows | ForEach-Object { Write-Host ("out-of-scope mailbox: " + (Format-Row $_)) }
        if (-not $outRows) {
            $ok = $false; Write-Host "FAIL: no $role row for the out-of-scope mailbox; the negative check proves nothing." -ForegroundColor Red
        } elseif ($outRows | Where-Object { "$($_.InScope)" -ne 'False' }) {
            $ok = $false; Write-Host "FAIL: $role reaches the out-of-scope mailbox." -ForegroundColor Red
        }
    }
    if ($memberRows | Where-Object { $_.RoleName -eq $RoleName -and $_.AllowedResourceScope -eq $ScopeName }) {
        Write-Host "Note: the single-mailbox setup ($ScopeName) still grants $RoleName; remove it with -Remove once the probes passed."
    }

    if (-not $ok) {
        Write-Host 'Verdict: NOT as intended.' -ForegroundColor Red
        Write-Host 'If the assignments were created minutes ago, Exchange may still be replicating them: run the script again later; it reuses what exists. The test itself bypasses the permission cache; Graph calls see a change only after it resets (30 minutes to 2 hours).'
        exit 1
    }
    Write-Host 'Verdict: all three roles are in scope for the member mailbox and not for the out-of-scope mailbox.' -ForegroundColor Green
    Write-Host 'Graph calls work once the cache resets: 30 minutes (idle app) to 2 hours (active app). Run the probes after that.'
    Write-Host 'Reminder: Entra "API permissions" of the app must hold no Calendars.* or Mail.* application permission.'
    exit 0
}

# --- Single mailbox ------------------------------------------------------------------------------

$expectedFilter = $null
if ($Mailbox) {
    $target = Get-Mailbox -Identity $Mailbox -ErrorAction Stop
    $targetObjectId = [string] $target.ExternalDirectoryObjectId
    if (-not $targetObjectId) { Fail 'The mailbox has no ExternalDirectoryObjectId; it cannot be scoped this way.' }
    $filterValue = if ($FilterProperty -eq 'EmailAddresses') { [string] $target.PrimarySmtpAddress } else { $targetObjectId }
    $expectedFilter = Format-Filter $FilterProperty $filterValue
}

# --- Remove --------------------------------------------------------------------------------------

if ($Remove) {
    # Check both objects before touching either: a foreign object with the same name stays.
    $assignment = Find-Assignment
    if ($assignment -and -not (Test-OwnAssignment $assignment)) {
        Fail "Role assignment $AssignmentName exists but does not give this app $RoleName on $ScopeName. Nothing removed; check it by hand."
    }
    $scope = Find-Scope
    if ($scope -and -not (Test-OwnScope $scope)) {
        Fail "Management scope $ScopeName has a filter this setup does not write$(if ($Mailbox) { ' for -Mailbox' }). Nothing removed; check it by hand."
    }

    $declined = 0
    if (-not $assignment) {
        Write-Host "Role assignment ${AssignmentName}: not present."
    } elseif ($PSCmdlet.ShouldProcess("role assignment $AssignmentName", 'Remove')) {
        # Confirmed above; Exchange's own prompt would let a "No" leave the grant behind a "removed".
        $assignment | Remove-ManagementRoleAssignment -Confirm:$false -ErrorAction Stop
        Wait-Gone "Role assignment $AssignmentName" { Find-Assignment }
        Write-Host "Role assignment $AssignmentName removed."
    } else { $declined++ }

    if (-not $scope) {
        Write-Host "Management scope ${ScopeName}: not present."
    } elseif ($declined -and -not $WhatIfPreference) {
        Write-Host "Management scope $ScopeName kept: its role assignment still uses it."
    } elseif ($PSCmdlet.ShouldProcess("management scope $ScopeName", 'Remove')) {
        $scope | Remove-ManagementScope -Confirm:$false -ErrorAction Stop
        Wait-Gone "Management scope $ScopeName" { Find-Scope }
        Write-Host "Management scope $ScopeName removed."
    } else { $declined++ }

    Write-Host 'Service principal pointer kept: it grants nothing on its own. Remove it with Remove-ServicePrincipal once no role assignment uses it.'
    if ($declined -and -not $WhatIfPreference) { Fail "$declined step(s) declined; not everything was removed." }
    Write-Host 'Done. Graph calls may keep working until the cache resets (30 minutes to 2 hours).'
    exit 0
}

# --- Create --------------------------------------------------------------------------------------

$matched = @(Get-Recipient -RecipientPreviewFilter $expectedFilter -ResultSize 2 -ErrorAction Stop)
if ($matched.Count -ne 1) { Fail "The scope filter matches $($matched.Count) recipients, expected exactly 1." }
$other = Get-Mailbox -Identity $OutOfScopeMailbox -ErrorAction Stop
if ($other.ExternalDirectoryObjectId -eq $targetObjectId) { Fail '-OutOfScopeMailbox is the same mailbox as -Mailbox.' }

# Check what exists before creating anything: a same-named object that is not this setup's stops the run.
$scope = Find-Scope
if ($scope -and -not (Test-OwnScope $scope)) {
    Fail "Management scope $ScopeName exists with another filter (another mailbox, -FilterProperty or a wider filter). Use another -ScopeName or run with -Remove first."
}
$assignment = Find-Assignment
if ($assignment -and -not (Test-OwnAssignment $assignment)) {
    Fail "Role assignment $AssignmentName exists but does not give this app $RoleName on $ScopeName. Check it by hand."
}

$declined = 0  # ShouldProcess said no: -WhatIf, or a step declined at -Confirm

# 1. Service principal pointer
if ($servicePrincipal) {
    Write-Host 'Service principal pointer: exists, reused.'
} elseif ($PSCmdlet.ShouldProcess("service principal pointer $DisplayName", 'Create')) {
    $servicePrincipal = New-ServicePrincipal -AppId $appIdText -ObjectId $spObjectIdText -DisplayName $DisplayName -ErrorAction Stop
    Write-Host 'Service principal pointer: created.'
} else { $declined++ }

# 2. Management scope for exactly one mailbox
if ($scope) {
    Write-Host "Management scope ${ScopeName}: exists, reused."
} elseif ($PSCmdlet.ShouldProcess("management scope $ScopeName", 'Create')) {
    $null = New-ManagementScope -Name $ScopeName -RecipientRestrictionFilter $expectedFilter -ErrorAction Stop
    Write-Host "Management scope ${ScopeName}: created."
} else { $declined++ }

# 3. Role assignment, restricted to the scope
if ($assignment) {
    Write-Host "Role assignment ${AssignmentName}: exists, reused."
} elseif ($PSCmdlet.ShouldProcess("role assignment $AssignmentName ($RoleName on $ScopeName)", 'Create')) {
    $null = New-ManagementRoleAssignment -Name $AssignmentName -Role $RoleName -App $spObjectIdText -CustomResourceScope $ScopeName -ErrorAction Stop
    Write-Host "Role assignment ${AssignmentName}: created."
} else { $declined++ }

if ($declined) {
    if ($WhatIfPreference) {
        Write-Host "Checks skipped (-WhatIf): $declined step(s) would run first."
        exit 0
    }
    Fail "$declined step(s) declined; nothing was checked. Run again and confirm every step."
}

# 4. Checks (bypass the permission cache)
Wait-Visible 'The service principal pointer' { Find-ServicePrincipal }
Wait-Visible "Management scope $ScopeName" { Find-Scope }
Wait-Visible "Role assignment $AssignmentName" { Find-Assignment }

$ok = $true
Write-Host '--- Test-ServicePrincipalAuthorization ---'

$inRows = @(Get-CalendarRows $target.DistinguishedName)
$inRows | ForEach-Object { Write-Host ("in-scope mailbox:     " + (Format-Row $_)) }
$hit = $inRows | Where-Object { $_.AllowedResourceScope -eq $ScopeName -and "$($_.InScope)" -eq 'True' }
if (-not $hit) { $ok = $false; Write-Host "FAIL: $RoleName is not InScope True for the mailbox via $ScopeName." -ForegroundColor Red }
# The group setup (-Group) may grant the same role through its own scope; any other scope is too wide.
if ($inRows | Where-Object {
        $_.AllowedResourceScope -ne $ScopeName -and -not (
            $_.AllowedResourceScope -eq $GroupScopeName -and "$($_.ScopeType)" -eq 'CustomRecipientScope')
    }) {
    $ok = $false; Write-Host "FAIL: the app holds $RoleName through another scope as well; remove it." -ForegroundColor Red
}

$outRows = @(Get-CalendarRows $other.DistinguishedName)
$outRows | ForEach-Object { Write-Host ("out-of-scope mailbox: " + (Format-Row $_)) }
if (-not $outRows) {
    $ok = $false; Write-Host "FAIL: no $RoleName row for the out-of-scope mailbox; the negative check proves nothing." -ForegroundColor Red
} elseif ($outRows | Where-Object { "$($_.InScope)" -ne 'False' }) {
    $ok = $false; Write-Host "FAIL: $RoleName reaches the out-of-scope mailbox." -ForegroundColor Red
}

if (-not $ok) { exit 1 }
Write-Host 'OK. Graph calls work once the cache resets: 30 minutes (idle app) to 2 hours (active app).' -ForegroundColor Green
Write-Host 'Reminder: Entra "API permissions" of the app must hold no Calendars.* or Mail.* application permission.'
exit 0
