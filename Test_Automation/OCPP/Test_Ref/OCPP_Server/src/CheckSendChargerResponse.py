import time
from time import strftime
#from OcppServerMain_Rev02 import *


class CHECK_SEND_CHARGER_RESPONSE():
    def __init__(self,):
        None
        self.CP_responce_delay = 0
        
        self.heart_reply    = 0
        self.boot_reply     = 0
        self.StatusNoti_reply    = 0   
        self.DataTransfer_reply  = 0
        self.Authorize_reply     = 0
        self.MeterValues_reply   = 0
        self.Diagnostics_reply   = 0
        self.StopTransaction_reply      = 0
        self.StartTransaction_reply     = 0
        self.StartTransaction_reply_3   = 0
        self.StartTransaction_reply_2   = 0        
        self.FirmwareStatusNoti_reply   = 0
        
    def SEND_CHARGER_RESPONCE(self,packet,unique_ID,connection,f): 
        packet_1 = '[3,' + unique_ID + packet
        org_pckt = packet_1
        CheckL_list=[]    
        for i in packet_1:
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
            packet_1 = opcode + SecondByte + First + Second + packet_1
        else:   
            pkt_len = chr(pkt_len)  
            packet_1 = opcode + pkt_len + packet_1
            test = []
            
        for i in packet_1:
            raw =hex(ord(i))
            test.append(raw)
            
        time.sleep(0.1)
        time.sleep(self.CP_responce_delay)
        connection.sendall(packet_1)
        Packet_SendTime= strftime("%Y:%m:%d_%H:%M:%S :")             
        print 'Transmit:',Packet_SendTime, org_pckt 
        CheckL_list=[]
        f.write('Transmit:')
        f.write(str(Packet_SendTime))
        f.write(org_pckt)
        f.write('\n')
        time.sleep(0.5) 
        
    def CHECK_CHARGER_RESPONCE(self,list_d,Reply_packet,connection,f,unique_ID):
        if Reply_packet=='"BootNotification"':
            #SEND_SERVER_REQUEST(GetConfig_empty,connection,f)
            #time.sleep(0.5)
            self.SEND_CHARGER_RESPONCE(self.boot_reply,unique_ID,connection,f)
                 
        elif Reply_packet=='"Heartbeat"':
          self.SEND_CHARGER_RESPONCE(self.heart_reply,unique_ID,connection,f)
                                             
        elif Reply_packet=='"StatusNotification"' :
            self.SEND_CHARGER_RESPONCE(self.StatusNoti_reply,unique_ID,connection,f) 
                                                  
        elif Reply_packet=='"DataTransfer"':
            self.SEND_CHARGER_RESPONCE(self.DataTransfer_reply,unique_ID,connection,f) 
                                                  
        elif Reply_packet=='"Authorize"':
            self.SEND_CHARGER_RESPONCE(self.Authorize_reply,unique_ID,connection,f)   
                                               
        elif Reply_packet=='"StartTransaction"' : 
            if list_d[3]== '{"connectorId":1':
                self.SEND_CHARGER_RESPONCE(self.StartTransaction_reply,unique_ID,connection,f)
            elif list_d[3]== '{"connectorId":2': 
                self.SEND_CHARGER_RESPONCE(self.StartTransaction_reply_2,unique_ID,connection,f)
            elif list_d[3]== '{"connectorId":3': 
                self.SEND_CHARGER_RESPONCE(self.StartTransaction_reply_3,unique_ID,connection,f)   
                                                 
        elif Reply_packet=='"MeterValues"':
            self.SEND_CHARGER_RESPONCE(self.MeterValues_reply,unique_ID,connection,f)  
                                                
        elif Reply_packet=='"StopTransaction"':
            self.SEND_CHARGER_RESPONCE(self.StopTransaction_reply,unique_ID,connection,f)  
                    
        elif Reply_packet=='"FirmwareStatusNotification"':
            self.SEND_CHARGER_RESPONCE(self.FirmwareStatusNoti_reply,unique_ID,connection,f)  
                    
        elif Reply_packet=='"DiagnosticsStatusNotification"':
            self.SEND_CHARGER_RESPONCE(self.Diagnostics_reply,unique_ID,connection,f)    
                                             
        else:
            f.close            
        list_d=[]      
        return list_d
    