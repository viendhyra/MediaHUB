# macOS: never concatenate device labels into AppleScript or shell syntax.
require 'json'
require 'open3'
def choose(title, rows)
  script = <<~APPLESCRIPT
    on run argv
      set chosen to choose from list (items 2 thru -1 of argv) with title "MediaHUB • Proxmox" with prompt (item 1 of argv) OK button name "Далее" cancel button name "Отмена"
      if chosen is false then return ""
      return item 1 of chosen
    end run
  APPLESCRIPT
  labels = rows.map.with_index{|r,i| "#{i+1}. "+yield(r).gsub(/[[:cntrl:]]/,' ')}
  abort 'Нет подходящих устройств. Системные, занятые и ZFS исключены.' if rows.empty?
  value,ok=Open3.capture2('/usr/bin/osascript','-e',script,'--',title,*labels)
  exit 0 unless ok.success? && labels.include?(value.chomp)
  rows.fetch(labels.index(value.chomp))
end
sock,target,path=ARGV
def query(sock,target,path,args)
  result,ok=Open3.capture2('/usr/bin/ssh','-S',sock,target,"python3 #{path}/pve_disk.py #{args}")
  abort 'Проверка узла не прошла' unless ok.success?
  JSON.parse(result)
end
abort unless path.match?(%r{\A/root/mh-disk\.[a-zA-Z0-9]{8}\z})
vm=choose('1 из 3 · Выберите машину MediaHUB',query(sock,target,path,'--vms')){|r| "#{r['name']}  ·  VM #{r['id']}  ·  #{r['state']}"}
id=vm.fetch('id')
abort unless id.match?(/\A[1-9][0-9]{2,8}\z/)
disk=choose("2 из 3 · VM #{id} · Только чтение, без форматирования",query(sock,target,path,"--choices #{id}")){|r| "#{r['model']}  ·  #{r['gb']} GB  ·  S/N #{r['serial']}  →  #{r['slot']}"}
key=disk.fetch('id')
abort unless key.match?(/\A[a-f0-9]{64}\z/)
puts '3 из 3 · Сверьте ВМ и серийный номер в Терминале.'
STDOUT.flush
exec('/usr/bin/ssh','-t','-S',sock,target,"python3 #{path}/pve_disk.py --attach #{id} #{key}")
