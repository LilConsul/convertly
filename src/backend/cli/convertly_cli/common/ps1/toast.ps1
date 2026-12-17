$ErrorActionPreference = 'Stop'
$manager = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = $manager::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
[void]$text.Item(0).AppendChild($xml.CreateTextNode($env:CONVERTLY_TITLE))
[void]$text.Item(1).AppendChild($xml.CreateTextNode($env:CONVERTLY_BODY))
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
if ($env:CONVERTLY_TAG) { $toast.Tag = $env:CONVERTLY_TAG; $toast.Group = 'convertly' }
$manager::CreateToastNotifier($env:CONVERTLY_APP_ID).Show($toast)
