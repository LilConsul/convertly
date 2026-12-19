$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$data = [System.Windows.Forms.DataObject]::new()
if ($env:CONVERTLY_AS_IMAGE) {
    $png = [System.IO.MemoryStream]::new([System.IO.File]::ReadAllBytes($env:CONVERTLY_PATH))
    $image = [System.Drawing.Image]::FromStream($png)
    # A bitmap on the clipboard has no transparency: programs that read only that one get white.
    $flat = [System.Drawing.Bitmap]::new($image.Width, $image.Height, 'Format24bppRgb')
    $canvas = [System.Drawing.Graphics]::FromImage($flat)
    $canvas.Clear([System.Drawing.Color]::White)
    $canvas.DrawImage($image, 0, 0, $image.Width, $image.Height)
    $canvas.Dispose()
    $data.SetData('PNG', $false, $png)
    $data.SetImage($flat)
} else {
    $files = [System.Collections.Specialized.StringCollection]::new()
    [void]$files.Add($env:CONVERTLY_PATH)
    $data.SetFileDropList($files)
}
# Keep the data once this process ends; retry while another program holds the clipboard.
[System.Windows.Forms.Clipboard]::SetDataObject($data, $true, 10, 100)
