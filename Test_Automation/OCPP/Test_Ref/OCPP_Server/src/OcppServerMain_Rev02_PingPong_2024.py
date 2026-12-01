import socket
import sys
import time
from time import strftime, sleep
from threading import Thread
import threading
from PyQt4 import QtCore, QtGui
from PyQt4.QtCore import QThread
from OcppServerGui_Rev02 import *
#from test import *
import hashlib
import base64
from CheckSendChargerResponse import * 
from CheckSendServerRequest import * 

     
class BackgroundThread(QtCore.QThread):
    '''Keeps the main loop responsive'''

    def __init__(self, worker):
        super(BackgroundThread, self).__init__()
        self.worker = worker
    def run(self):
        '''This starts the thread on the start() call'''        
        while self.worker.running:
            QtGui.qApp.processEvents()
            #print("Updating the main loop")
            time.sleep(0.1)

class StartSimulatorThread(QThread,object):
    def __init__(self,object):
        QThread.__init__(self)
        self.object=object
    def __del__(self):
        self.wait()
    def run(self):        
        self.object.start_test() # main code
        ##self.object.test_progress_bar() # progress bar test code
     

class OCPP_SERVER_SIMULATOR_MAIN(QtGui.QMainWindow):
    def __init__(self):        
        super(OCPP_SERVER_SIMULATOR_MAIN,self).__init__()
        self.ui=Ui_Dialog()
        self.ui.setupUi(self)
        self.ui.running=True
        self.show()
        self.background=BackgroundThread(self.ui)
        self.startsimulatorthread=StartSimulatorThread(self)
        self.background.start()
        self.BUTTON_FUNTIONS()
        self.timer_1_second = 0 
        self.sock = 0
        self.connection = 0
        self.f = 0
        self.run_flag = True
        self.hanshake_Success = False
        self.extendedreturnflag = True
        self.Log_file_SendTime = 0
        self.SendTime = '2024-10-05T10:14:22222222Z'
        self.CheckSendChargerResp = CHECK_SEND_CHARGER_RESPONSE()
        self.CheckSendServerRequest = CHECK_SEND_SERVER_REQUEST()
        self.testflag = False 
    def TIMER_1_SECOND(self):
        None
        #self.UPDATE_PARAMETERS()        
        self.timer_1_second = threading.Timer(1.0, self.TIMER_1_SECOND)
        self.timer_1_second.start()
    
    def START_TIMER(self):
        None
        self.TIMER_1_SECOND()
    
    def STOP_TIMER(self):
        None
        self.timer_1_second.cancel()
        
    def BUTTON_FUNTIONS(self):
        self.ui.pushButton.clicked.connect(self.START_SIMULATOR)
        self.ui.pushButton_2.clicked.connect(self.STOP_SIMULATOR)
        
    def START_SIMULATOR(self):
        print "SIMULATOR STARTED..."
        self.startsimulatorthread.start()
        
    def STOP_SIMULATOR(self):
        print "SIMULATOR STOPPED.."
        self.STOP_TIMER()
        self.run_flag=False
        self.hanshake_Success = False
        #self.ui.lineEdit_3.setDisabled(False)
        self.ui.doubleSpinBox.setEnabled(True)
        self.ui.lineEdit.setDisabled(False)
        #self.connection.close()
        #self.sock.close()
        #self.sock.shutdown(self.sock)
        self.startsimulatorthread.terminate()      
        
    def start_test(self):
        self.START_TIMER()
        self.run_flag=True
        self.MAIN_FUNCTION()
        
    def SEND_SERVER_REQUEST(self,packet,connection): #Send CMS packet.req from this function
        Packet_SendTime= strftime("%Y:%m:%d_%H:%M:%S :")             
        print 'Transmit:',Packet_SendTime, packet
        CheckL_list=[]
        for i in packet:
            raw =hex(ord(i))
            CheckL_list.append(raw)
        pkt_len = len(CheckL_list)
        opcode = chr(129)
        if pkt_len > 125 :
            SecondByte = chr(126) #Changed from FE to 7E i.e. 254 to 126
            pkt_len = hex(pkt_len)
            pkt_len = pkt_len[2:]
            if len(pkt_len) == 3 :
                First = int(pkt_len[0],16)
                First = chr(First)
                Second = int(pkt_len[1:],16)
                Second = chr(Second)
            else:            
                First = chr(0)
                Second = int(pkt_len[0:],16)
                Second = chr(Second)
            packet = opcode + SecondByte + First + Second + packet
        else:   
            pkt_len = chr(pkt_len)  
            packet = opcode + pkt_len + packet
        test = []
        for i in packet:
            raw =hex(ord(i))
            test.append(raw)
        connection.sendall(packet)
        CheckL_list=[]
        self.f.write('Transmit:')
        self.f.write(str(Packet_SendTime))
        self.f.write(packet)
        self.f.write('\n')
        time.sleep(0.5)  
                
    def CHECK_TO_SEND_SERVER_REQUEST(self,ui,connection):
        if self.ui.checkBox.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Clear_cache,connection)                  
            self.ui.checkBox.setChecked(False)
        elif self.ui.checkBox_3.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Data_transfer,connection)
            self.ui.checkBox_3.setChecked(False)
        elif self.ui.checkBox_6.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.RemoteStart,connection) 
            self.ui.checkBox_6.setChecked(False)
        elif self.ui.checkBox_7.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.RemoteStop,connection) 
            self.ui.checkBox_7.setChecked(False)
        elif self.ui.checkBox_8.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.ReserveNow,connection) 
            self.ui.checkBox_8.setChecked(False)
        elif self.ui.checkBox_9.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.CancelReserv,connection) 
            self.ui.checkBox_9.setChecked(False)
        elif self.ui.checkBox_10.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.ChangeAvailibilty,connection) 
            self.ui.checkBox_10.setChecked(False)
        elif self.ui.checkBox_16.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.GetConfig,connection)
            self.ui.checkBox_16.setChecked(False)
        elif self.ui.checkBox_13.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.GetConfig_empty,connection)
            self.ui.checkBox_13.setChecked(False)
        elif self.ui.checkBox_17.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.ChangeConfig,connection)
            self.ui.checkBox_17.setChecked(False)
        elif ui.checkBox_4.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Reset,connection)
            self.ui.checkBox_4.setChecked(False)
        elif self.ui.checkBox_5.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.unlock_connector,connection)
            self.ui.checkBox_5.setChecked(False)
        elif self.ui.checkBox_12.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Trigger,connection) 
            self.ui.checkBox_12.setChecked(False)
        elif self.ui.checkBox_18.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Firmare_Update,connection) 
            self.ui.checkBox_18.setChecked(False)
        elif self.ui.checkBox_19.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Diagnostics_upload,connection) 
            self.ui.checkBox_19.setChecked(False)
        elif self.ui.checkBox_20.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Send_Local_List,connection) 
            self.ui.checkBox_20.setChecked(False) 
        elif self.ui.checkBox_21.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Send_Local_List_empty,connection) 
            self.ui.checkBox_21.setChecked(False)      
        elif self.ui.checkBox_11.isChecked()==True:                      
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.GetLocalListVersion,connection) 
            self.ui.checkBox_11.setChecked(False) 

        elif ui.checkBox_2.isChecked()==True: #Added to send any Packet              
            self.SEND_SERVER_REQUEST(self.CheckSendServerRequest.Send_any_packet,connection) 
            ui.checkBox_2.setChecked(False)
    
    def SYNC_GUI_PARAMETERS(self):  
         
        self.CheckSendChargerResp.StatusNoti_reply   = ',  {}]''\r\n'
        self.CheckSendChargerResp.DataTransfer_reply = ',{"data":"dummy","status":"Accepted"}]''\r\n'
        #self.CheckSendChargerResp.MeterValues_reply  = ',{}]' #'[2,"6ef6a71a-4843-41bf-a211-33b5b4ad2329"],"RemoteStopTransaction",{"transactionId":150964763}]''\r\n'
        #self.CheckSendChargerResp.MeterValues_reply  = ',{}]' '\r\n'
        self.CheckSendChargerResp.MeterValues_reply  = ',    {}]' #'[2,"6ef6a71a-4843-41bf-a211-33b5b4ad2329","RemoteStopTransaction",{"transactionId":150964763}]'
        self.CheckSendChargerResp.Authorize_reply    = ',{"idTagInfo":{"status": "'+str(self.ui.comboBox_15.currentText())+'", "expiryDate":      "2030-09-25T13:50:01Z","parentIdTag": null}}]''\r\n'
        #self.CheckSendChargerResp.Authorize_reply   = ', {"idTagInfo":{"status":"'+str(self.ui.comboBox_15.currentText())+'"}}]'
        
        self.CheckSendChargerResp.boot_reply         = ',    {"interval": 10,     "currentTime":    "2026-02-18T10:52:40.771966+00:00",    "status":    "Accepted"}]''\r\n'
        
        #self.CheckSendChargerResp.boot_reply         = ',{"status":"'+str(self.ui.comboBox_8.currentText())+'","currentTime":"'+self.SendTime+'","interval":10}]''\r\n'

        self.CheckSendChargerResp.heart_reply        = ',   {"currentTime":    "2026-02-19T10:53:08.132595"}]''\r\n'
        #self.CheckSendChargerResp.heart_reply        = ',{"currentTime":"'+self.SendTime+'"}]''\r\n'

        
        
        #self.CheckSendChargerResp.StartTransaction_reply   = ',{"idTagInfo":{"status":"Accepted","expiryDate":"2020-09-25T13:50:01Z","parentIdTag":"PARENT"},"transactionId":150964763}]''\r\n'
        #self.CheckSendChargerResp.StartTransaction_reply_2   = ',{"transactionId":150964763,"idTagInfo":{"status":"Accepted","expiryDate":"2020-09-25T13:50:01Z","parentIdTag":"PARENT"}}]''\r\n'
       
        #self.CheckSendChargerResp.StartTransaction_reply   = ',{"idTagInfo":{"status":"Accepted"},"transactionId":150964763}]''\r\n'
        #self.CheckSendChargerResp.StartTransaction_reply   = ',{"transactionId":150964763,"idTagInfo":{"status":"Accepted","expiryDate":"2019-09-25T13:50:01Z"}}]''\r\n'
         
        self.CheckSendChargerResp.StartTransaction_reply   = ', {"idTagInfo": {"status": "'+str(self.ui.comboBox_14.currentText())+'"}, "transactionId": 150964764}]''\r\n' 
        #self.CheckSendChargerResp.StartTransaction_reply_2 = ',{"idTagInfo":{"status":"'+str(self.ui.comboBox_14.currentText())+'"},"transactionId":150964764}]''\r\n'
        #self.CheckSendChargerResp.StartTransaction_reply_3 = ',{"idTagInfo":{"status":"'+str(self.ui.comboBox_14.currentText())+'"},"transactionId":150964765}]''\r\n'
        self.CheckSendChargerResp.StopTransaction_reply    = ',   {"idTagInfo":{"status":  "'+str(self.ui.comboBox_16.currentText())+'"}}]''\r\n'
        self.CheckSendChargerResp.FirmwareStatusNoti_reply = ',{}]''\r\n'
        self.CheckSendChargerResp.Diagnostics_reply        = ',{}]''\r\n'
        self.CheckSendServerRequest.Clear_cache            = '[2,"980","ClearCache",{}]''\r\n'
        self.CheckSendServerRequest.Data_transfer          = '[2,"984","DataTransfer",{"vendorId":"CPV07","messageId":"demo","data":"sample"}]''\r\n'
        self.CheckSendServerRequest.GetLocalListVersion   =  '[2,"917","GetLocalListVersion",{}]''\r\n'
        
        self.CheckSendChargerResp.CP_responce_delay = int(float(self.ui.doubleSpinBox_2.text())) 
        
        self.CheckSendServerRequest.Send_any_packet = str(self.ui.lineEdit_10.text()) + '\r\n'
    
        if self.ui.comboBox_11.currentIndex() == 0:
            Remote_id_tag = '"211535"' #'"5169F25656"'        
        elif self.ui.comboBox_11.currentIndex() == 1:
            Remote_id_tag = '"516A63"'         
        else:
            Remote_id_tag = '"516964"' 
            
        Stop_tran = '150964763'  
        self.CheckSendServerRequest.RemoteStart = '[2,"987","RemoteStartTransaction",{"connectorId":'+str(self.ui.comboBox_11.currentText())+',"idTag":'+Remote_id_tag+'}]''\r\n'
        
        if self.ui.comboBox_12.currentIndex() == 0:
            Stop_tran = '150964763'      #'1509647633606' 
        elif self.ui.comboBox_12.currentIndex() == 1:
            Stop_tran = '150964764'       
        else:
            Stop_tran = '150964765'
         
        self.CheckSendServerRequest.RemoteStop = '[2,"990","RemoteStopTransaction",{"transactionId":'+Stop_tran+'}]''\r\n'
     
        if self.ui.comboBox_9.currentIndex() == 0:
            Reserve_id_tag = '"0408321EBB1E89"'#'"45045E6000069627"' 
            reservationId = '15094043'       
        elif self.ui.comboBox_9.currentIndex() == 1:
            Reserve_id_tag = '"0408321EBB1E89"'#'"211536"'  
            reservationId = '15094044'         
        else:
            Reserve_id_tag = '"0408321EBB1E89"'#"211537"'    
            reservationId = '15094045'          
        if self.ui.comboBox_10.currentIndex() == 0:
            cancelreservationId = '15094043'       
        elif self.ui.comboBox_10.currentIndex() == 1:
            cancelreservationId = '15094044'         
        else:
            cancelreservationId = '15094045'  
            
        #self.CheckSendServerRequest.ReserveNow =       '[2,"992","ReserveNow",{"connectorId":'+str(self.ui.comboBox_9.currentText())+',"idTag":'+Reserve_id_tag+',"parentIdTag":"0","reservationId":'+reservationId+',"expiryDate":"2020-09-09T14:25:01Z"}]''\r\n'
        self.CheckSendServerRequest.ReserveNow =       '[2,"992","ReserveNow",{"connectorId":'+str(self.ui.comboBox_9.currentText())+',"idTag":'+Reserve_id_tag+',"parentIdTag":"0","reservationId":'+reservationId+',"expiryDate":"'+str(self.ui.lineEdit_4.text())+'"}]''\r\n'
        self.CheckSendServerRequest.CancelReserv =     '[2,"993","CancelReservation",{"reservationId":'+cancelreservationId+'}]''\r\n'        
        self.CheckSendServerRequest.ChangeAvailibilty= '[2,"998","ChangeAvailability",{"connectorId":'+str(self.ui.comboBox_6.currentText())+',"type":"'+str(self.ui.comboBox_5.currentText())+'"}]''\r\n'        
        self.CheckSendServerRequest.GetConfig =        '[2,"974","GetConfiguration",{"key":["'+str(self.ui.comboBox.currentText())+'"]}]''\r\n' 
        self.CheckSendServerRequest.GetConfig_empty =  '[2,"974","GetConfiguration",{"key":[]}]''\r\n'    
        self.CheckSendServerRequest.ChangeConfig=      '[2,"979","ChangeConfiguration",{"key":"'+str(self.ui.comboBox_2.currentText())+'","value":"'+str(self.ui.lineEdit_2.text())+'"}]''\r\n'
        self.CheckSendServerRequest.Reset =            '[2,"985","Reset",{"type":"'+str(self.ui.comboBox_7.currentText())+'"}]''\r\n'
        self.CheckSendServerRequest.unlock_connector = '[2,"981","UnlockConnector",{"connectorId":'+str(self.ui.comboBox_13.currentText())+'}]''\r\n'
        self.CheckSendServerRequest.Trigger_WC =       '[2,"975","TriggerMessage",{"requestedMessage":"'+str(self.ui.comboBox_3.currentText())+'","connectorId":'+str(self.ui.comboBox_4.currentText())+'}]''\r\n'
        self.CheckSendServerRequest.Trigger_WOC =      '[2,"975","TriggerMessage",{"requestedMessage":"'+str(self.ui.comboBox_3.currentText())+'"}]''\r\n'  
        
        if  str(self.ui.comboBox_3.currentText()) == 'MeterValues' or  str(self.ui.comboBox_3.currentText()) == 'StatusNotification':
            self.CheckSendServerRequest.Trigger = self.CheckSendServerRequest.Trigger_WC
        else:
            self.CheckSendServerRequest.Trigger = self.CheckSendServerRequest.Trigger_WOC
         
        self.CheckSendServerRequest.Send_Local_List =       '[2,"33","SendLocalList",{"listVersion":2,"localAuthorizationList":[{"idTag":"899999","idTagInfo":{"status":"Accepted","expiryDate":"2029-11-02T16:41:37Z","parentIdTag":"NULL"}},{"idTag":"799999","idTagInfo":{"status":"Accepted","expiryDate":"2019-11-02T16:41:37Z","parentIdTag":"NULL"}}],"updateType":"Full"}]''\r\n'
        self.CheckSendServerRequest.Send_Local_List_empty = '[2,"545","SendLocalList",{"listVersion":2,"localAuthorizationList":[],"updateType":"Full"}]''\r\n'
        self.CheckSendServerRequest.Diagnostics_upload =    '[2,"432","GetDiagnostics",{"location":"'+str(self.ui.lineEdit_7.text())+'/","retries":3,"retryInterval":2,"startTime":"'+str(self.ui.lineEdit_4.text())+'","stopTime":"'+str(self.ui.lineEdit_5.text())+'"}]''\r\n'
        self.CheckSendServerRequest.Firmare_Update =        '[2,"232","UpdateFirmware",{"location":"'+str(self.ui.lineEdit_7.text())+'/'+str(self.ui.lineEdit_8.text())+'","retries":3,"retrieveDate":"'+str(self.ui.lineEdit_4.text())+'","retryInterval":2}]''\r\n'
        #ftp://validation:Val_123@172.16.65.130:21/EV_Charger
        
    def CREATE_HANDSHAKE_RESPONCE(self,list):
        Default_key = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'   
        Handshake_list = []
        for i in list:
            hand_1 = chr(int(i,16)) 
            Handshake_list.append(hand_1)
        Handshake_list = ''.join(map(str, Handshake_list))
        Handshake_list = Handshake_list.split('\r\n')   
        Rcvd_key =  Handshake_list[6]
        Rcvd_key = Rcvd_key.split(':') 
        Rcvd_key = Rcvd_key[1]
        Rcvd_key = Rcvd_key[1:] 
        SHA_1 = Rcvd_key + Default_key    
        SHA_1 = hashlib.sha1(SHA_1).digest()
        WebsocketKey = base64.b64encode(SHA_1)                                                      
        handshake = ('HTTP/1.1 101 Switching Protocols' '\r\n'
                     'Upgrade: websocket' '\r\n'
                     'Connection: Upgrade' '\r\n' 
                     'Sec-WebSocket-Accept: ' + WebsocketKey + '\r\n' 
                     'Sec-WebSocket-Protocol: ocpp1.6' '\r\n' '\r\n')
        return handshake   
    
    def CREATE_WS_SOCKET_CONNECTION(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        Lap_hostname = socket.gethostname()    
        IPAddr = socket.gethostbyname(Lap_hostname)
        ServerIP = IPAddr #self.ui.lineEdit_3.text()
        serverPort = int(float(self.ui.doubleSpinBox.text()))
        server_address = (ServerIP, serverPort)   
        print >>sys.stderr, 'starting up on %s port %s' % server_address
        self.sock.bind(server_address)
        self.sock.listen(1) #Argument 1 means it can handle the one client, if 2 it can handle two client a a time. 
        print 'Waiting for a connection...'
        self.connection , client_address = self.sock.accept()
        print 'TCP :',client_address 
        print '\n'        
        return self.connection
            
    def MAIN_FUNCTION(self):          
        #self.ui.lineEdit_3.setDisabled(True)
        self.ui.doubleSpinBox.setEnabled(False)
        self.ui.lineEdit.setDisabled(True)
        self.connection = self.CREATE_WS_SOCKET_CONNECTION()
        list_d=[]      
        try:
            Log_file_SendTime=  '_'+str(strftime("dtd_%Y%m%d_%H%M%Shrs"))
            File_name= self.ui.lineEdit.text()+Log_file_SendTime+'.txt'     
            while self.run_flag == True: 
                data = []  
                try:
                    self.connection.settimeout(1)           
                    data = self.connection.recv(3000)     
                    self.connection.settimeout(None)  
                except:
                    pass   
                self.SendTime= strftime("%Y-%m-%dT%H:%M:%SZ")            
                self.f= open('OcppLogs\ '+ File_name,"a+")
            
                self.SYNC_GUI_PARAMETERS()
                if self.extendedreturnflag == True:
                    Raw_data_list=[]
                else:
                    None                
                for i in data:
                    raw =hex(ord(i))
                    Raw_data_list.append(raw)
                    
                while Raw_data_list != [] and self.run_flag == True :
                    RawDATA = Raw_data_list #raw data for print use only
                    #print 'Rs', RawDATA
                    #print 'RL',Raw_data_list
                    if Raw_data_list[0]=='0x47' and Raw_data_list[1]=='0x45' and Raw_data_list[2]=='0x54':
                        print data
                        self.f.write(str(data))
                        self.f.write('\n') 
                        if self.testflag == False:
                            handshake = self.CREATE_HANDSHAKE_RESPONCE(Raw_data_list)
                            time.sleep(2)
                            self.connection.sendall(handshake)
                            print handshake
                            self.hanshake_Success = False
                            self.testflag = True
                        else:
                            handshake = self.CREATE_HANDSHAKE_RESPONCE(Raw_data_list)
                            self.connection.sendall(handshake)
                            print handshake
                            self.hanshake_Success = True
                        self.f.write(handshake)
                        self.f.write('\n') 
                        time.sleep(2)
                        Raw_data_list=[]                       
                    else:
                        mask_code=[]
                        #if Raw_data_list[0]=='0x89':
                        if (Raw_data_list[0]=='0x1' or Raw_data_list[0]=='0x80' or Raw_data_list[0]=='0x81') and Raw_data_list[1] != '0xfe':
                            max_data = int((Raw_data_list[1]),16) - 128
                            Required_convrt_data = Raw_data_list[6:]
                            remove_data = Raw_data_list[:6]
                            mask_code_1 = remove_data[2:]
                            for i in mask_code_1:
                                    i = chr(int(i,16))
                                    mask_code.append(i)
                            for i in remove_data:
                                Raw_data_list.remove(i)
                            Required_convrt_data = Required_convrt_data[:max_data]
                            
                        elif Raw_data_list[1]=='0xfe':
                            Secondbyte = Raw_data_list[3]
                            Secondbyte = Secondbyte[2:]
                            if len(Secondbyte)==1:
                                Secondbyte = "%s%s" % ('0',Secondbyte)
                            MaxData_1 ="%s%s" % (Raw_data_list[2],Secondbyte)
                            max_data = int(MaxData_1,16)
                            Required_convrt_data = Raw_data_list[8:]
                            if max_data == len(Required_convrt_data) : 
                                Required_convrt_data = Raw_data_list[8:]
                                remove_data = Raw_data_list[:8]
                                mask_code_1 = remove_data[4:]
                                for i in mask_code_1:
                                        i = chr(int(i,16))
                                        mask_code.append(i)
                                for i in remove_data:
                                    Raw_data_list.remove(i)
                                #print ' MAXData', max_data
                                Required_convrt_data = Required_convrt_data[:max_data]

                                self.extendedreturnflag = True
                            else:
                                self.extendedreturnflag = False
                                break
                            
                        elif Raw_data_list[0]=='0x89' and len(Raw_data_list)==6:# or Raw_data_list[0]=='0x8A':
                            print 'ping or pong received'
                            print Raw_data_list
                            opcode_1 = chr(138)
                            pkt_ln = chr(0)
                            
                            #print 'opcode', opcode_1
                            Reply_1 = 'hello'
                            sendpkt = opcode_1 + pkt_ln
                            time.sleep(0.1) 
                            self.connection.sendall(sendpkt)
                            time.sleep(0.1) 
                            print 'Pong sent'
                            break
                        else:
                            print 'Wrong packet'
                            print 'Raw_data_list -',RawDATA
                            self.f.write('wrong Packet')
                            self.f.write(str(RawDATA))
                            self.f.write('/n')
                            break
                        index = 0
                        for i in Required_convrt_data: 
                            test = int(i,16) ^ ord(mask_code[index])
                            test= chr(test)
                            if test == '\n' or test == '\t':
                                None
                            else:
                                list_d.append(test)            
                            index = index+1
                            if index == 4:
                                index= 0                        
                        try :
                            for i in Required_convrt_data:
                                Raw_data_list.remove(i)  
                        except Exception, err:
                            print err           
    
                        if len(Required_convrt_data) >= max_data and list_d[-1]==']' :
                            list_d = ''.join(map(str, list_d))
                            test_flag = list_d
                            list_d = list_d.split(',')              
                            Packet_RecTime= strftime("%Y:%m:%d_%H:%M:%S :")             
                            print 'Received:',Packet_RecTime, test_flag
                                                    
                            self.f.write('Received:')
                            self.f.write(str(Packet_RecTime))
                            self.f.write(str(test_flag))
                            self.f.write('\n')  
                            if len(list_d) >1:              
                                Unique_ID = list_d[1]
                                Reply_packet = list_d[2]
                                list_d= self.CheckSendChargerResp.CHECK_CHARGER_RESPONCE(list_d, Reply_packet, self.connection, self.f, Unique_ID)
                                 
                            else:                             
                                None
                            list_d=[]
                        else:
                            None
                self.CHECK_TO_SEND_SERVER_REQUEST(self.ui,self.connection)
        finally:
            self.connection.close()  
            
        
if __name__ == "__main__":
    app = QtGui.QApplication(sys.argv)
    OCPP_simulator=OCPP_SERVER_SIMULATOR_MAIN()
    OCPP_simulator.show()
    sys.exit(app.exec_())
          

    
    
